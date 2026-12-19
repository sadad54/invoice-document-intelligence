"""Synthetic invoice dataset with exact ground truth and deliberately planted errors.

    uv run python -m eval.generator --out eval/data --seed 7

Produces text PDFs (5 layouts), degraded scans (PDF/PNG/TIFF), a multi-invoice batch PDF, matching
XLSX/CSV exports (with planted PDF-vs-Excel mismatches), broken files, and a 1,000-page PDF.
Everything is deterministic for a given seed. manifest.json is the ground truth.
"""

import argparse
import io
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import cv2
import numpy as np
import openpyxl
import pymupdf
from faker import Faker
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

TWO = Decimal("0.01")
W, H = A4

PRODUCTS = [
    ("Steel bolts M8", "0.25"), ("Copper wire 2mm", "4.50"), ("Consulting hours", "120.00"),
    ("Office chairs", "189.99"), ("Printer paper A4 (box)", "32.40"), ("Laptop stand", "45.00"),
    ("Cloud hosting - monthly", "310.00"), ("Safety gloves (pair)", "3.75"), ("LED panel 600x600", "27.80"),
    ("Hydraulic hose 1m", "18.20"), ("Software licence (seat)", "59.00"), ("Freight charge", "85.00"),
    ("Cleaning service", "220.00"), ("Packaging tape", "2.10"), ("Ethernet cable 5m", "6.90"),
    ("Training workshop", "950.00"), ("Pallet rental", "12.00"), ("Fuel surcharge", "41.25"),
]


@dataclass
class Line:
    description: str
    quantity: str
    unit_price: str
    amount: str


@dataclass
class Truth:
    invoice_id: str  # dataset-internal key
    invoice_number: str | None
    invoice_date: str | None  # ISO
    due_date: str | None
    supplier_name: str
    buyer_name: str
    currency: str
    subtotal: str
    tax: str
    total: str
    line_items: list[Line]
    template: str
    planted: list[str] = field(default_factory=list)  # wrong_total, line_math, missing_number, ...
    printed_total: str | None = None


@dataclass
class Supplier:
    name: str
    address: str
    currency: str
    number_fmt: str
    date_fmt: str
    template: str
    tax_rate: Decimal


def q2(d: Decimal) -> Decimal:
    return d.quantize(TWO, rounding=ROUND_HALF_UP)


def fmt_amount(d: Decimal, style: str) -> str:
    s = f"{d:,.2f}"
    if style == "eu":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def fmt_date(d: date, fmt: str) -> str:
    return {
        "iso": d.isoformat(),
        "dmy": d.strftime("%d/%m/%Y"),
        "long": d.strftime("%B %d, %Y"),
        "short": d.strftime("%d %b %Y"),
    }[fmt]


class Generator:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.fake = Faker("en_GB")
        Faker.seed(seed)
        templates = ["classic", "modern", "minimal", "tax", "ledger"]
        currencies = ["USD", "EUR", "GBP", "BDT", "USD", "GBP"]
        self.suppliers = []
        for i in range(14):
            self.suppliers.append(Supplier(
                name=self.fake.company() + self.rng.choice([" Ltd", " Inc", " LLC", " Limited", " PLC", ""]),
                address=self.fake.address().replace("\n", ", "),
                currency=currencies[i % len(currencies)],
                number_fmt=self.rng.choice(["INV-{n:05d}", "{y}/{n:04d}", "{p}{n:06d}", "SI-{y}-{n:04d}"]),
                date_fmt=self.rng.choice(["iso", "dmy", "long", "short"]),
                template=templates[i % len(templates)],
                tax_rate=Decimal(self.rng.choice(["0", "5", "10", "15", "20"])),
            ))
        self.counter = 1000

    def invoice(self, n_lines: int | None = None) -> Truth:
        sup = self.rng.choice(self.suppliers)
        self.counter += self.rng.randint(1, 9)
        d = date(2026, 1, 1) + timedelta(days=self.rng.randint(0, 330))
        due = d + timedelta(days=self.rng.choice([14, 30, 45, 60]))
        prefix = "".join(w[0] for w in sup.name.split()[:2]).upper()
        number = sup.number_fmt.format(n=self.counter, y=d.year, p=prefix)
        lines = []
        for _ in range(n_lines or self.rng.randint(1, 8)):
            desc, price = self.rng.choice(PRODUCTS)
            qty = Decimal(self.rng.choice([1, 1, 2, 3, 5, 8, 10, 12, 20, 50, 100]))
            price_d = q2(Decimal(price) * Decimal(self.rng.uniform(0.8, 1.25)))
            lines.append(Line(desc, str(qty), str(price_d), str(q2(qty * price_d))))
        subtotal = sum((Decimal(li.amount) for li in lines), Decimal(0))
        tax = q2(subtotal * sup.tax_rate / 100)
        return Truth(
            invoice_id="", invoice_number=number, invoice_date=d.isoformat(), due_date=due.isoformat(),
            supplier_name=sup.name, buyer_name=self.fake.company(), currency=sup.currency,
            subtotal=str(q2(subtotal)), tax=str(tax), total=str(q2(subtotal + tax)), line_items=lines,
            template=sup.template,
        )

    def supplier_of(self, t: Truth) -> Supplier:
        return next(s for s in self.suppliers if s.name == t.supplier_name)

    def plant(self, t: Truth, kind: str) -> None:
        t.planted.append(kind)
        if kind == "wrong_total":
            t.printed_total = str(q2(Decimal(t.total) + Decimal(self.rng.choice(["10.00", "1.50", "100.00"]))))
        elif kind == "line_math":
            li = t.line_items[0]
            li.amount = str(q2(Decimal(li.amount) + Decimal("5.00")))
            # keep the document internally consistent apart from the planted line error
            subtotal = sum((Decimal(x.amount) for x in t.line_items), Decimal(0))
            tax = q2(subtotal * self.supplier_of(t).tax_rate / 100)
            t.subtotal, t.tax, t.total = str(q2(subtotal)), str(tax), str(q2(subtotal + tax))
        elif kind == "missing_number":
            t.invoice_number = None
        elif kind == "missing_date":
            t.invoice_date = None


# --- rendering ------------------------------------------------------------------------------------

def _draw_invoice(c: canvas.Canvas, t: Truth, sup: Supplier, page_markers: bool = True) -> int:
    """Draw one invoice, flowing onto more pages if needed. Returns the number of pages used."""
    style = "eu" if sup.currency == "EUR" else "std"
    sym = {"USD": "$", "GBP": "£"}.get(sup.currency, "")  # € has no glyph in the base-14 fonts
    tpl = t.template

    def amt(v: str) -> str:
        return fmt_amount(Decimal(v), style)

    rows_per_page = 22
    chunks = [t.line_items[i : i + rows_per_page] for i in range(0, len(t.line_items), rows_per_page)] or [[]]
    n_pages = len(chunks)
    for pi, chunk in enumerate(chunks):
        y = H - 50
        font = "Helvetica"
        if pi == 0:
            if tpl == "modern":
                c.setFillColorRGB(0.15, 0.3, 0.55)
                c.rect(0, H - 90, W, 90, fill=1, stroke=0)
                c.setFillColorRGB(1, 1, 1)
            c.setFont("Helvetica-Bold", 16)
            c.drawString(50, y, t.supplier_name)
            c.setFont(font, 9)
            c.drawString(50, y - 14, sup.address[:90])
            c.setFillColorRGB(0, 0, 0)
            title = "TAX INVOICE" if tpl == "tax" else "INVOICE"
            c.setFont("Helvetica-Bold", 20 if tpl != "minimal" else 13)
            c.drawRightString(W - 50, H - 50 if tpl != "modern" else H - 120, title)
            y = H - 140
            c.setFont(font, 10)
            meta = []
            if t.invoice_number:
                label = {"classic": "Invoice No:", "modern": "Invoice #", "minimal": "No.", "tax": "Invoice Number:",
                         "ledger": "Invoice No."}[tpl]
                meta.append(f"{label} {t.invoice_number}")
            if t.invoice_date:
                meta.append(("Date: " if tpl == "minimal" else "Invoice Date: ")
                            + fmt_date(date.fromisoformat(t.invoice_date), sup.date_fmt))
            meta.append("Due Date: " + fmt_date(date.fromisoformat(t.due_date), sup.date_fmt))
            if tpl in ("classic", "tax", "ledger"):
                meta.append(f"Currency: {sup.currency}")
            for line in meta:
                c.drawString(330, y, line)
                y -= 14
            yb = H - 140
            c.drawString(50, yb, "Bill To:")
            c.drawString(50, yb - 14, t.buyer_name)
            y = min(y, yb - 40) - 20
        else:
            c.setFont("Helvetica-Bold", 11)
            c.drawString(50, y, f"{t.supplier_name} - continued")
            y -= 30
        c.setFont("Helvetica-Bold", 10)
        cols = [50, 330, 390, 480]
        for x, h in zip(cols, ["Description", "Qty", "Unit Price", "Amount"], strict=True):
            c.drawString(x, y, h)
        y -= 6
        c.line(50, y, W - 50, y)
        y -= 14
        c.setFont("Helvetica", 10)
        for li in chunk:
            c.drawString(cols[0], y, li.description)
            c.drawString(cols[1], y, li.quantity)
            c.drawString(cols[2], y, (sym if tpl == "ledger" else "") + amt(li.unit_price))
            c.drawString(cols[3], y, (sym if tpl == "ledger" else "") + amt(li.amount))
            y -= 16
        if pi == n_pages - 1:
            y -= 10
            c.line(330, y + 8, W - 50, y + 8)
            tax_label = {"tax": "GST", "modern": "VAT"}.get(tpl, "Tax")
            printed_total = t.printed_total or t.total
            for label, v in (("Subtotal:", t.subtotal), (f"{tax_label}:", t.tax), ("Total:", printed_total)):
                c.setFont("Helvetica-Bold" if label == "Total:" else "Helvetica", 10)
                c.drawString(330, y, label)
                c.drawRightString(W - 50, y, f"{sym}{amt(v)}" if sym else f"{amt(v)} {sup.currency}")
                y -= 16
        if page_markers:
            c.setFont("Helvetica", 8)
            c.drawCentredString(W / 2, 30, f"Page {pi + 1} of {n_pages}")
        c.showPage()
    return n_pages


def render_pdf(invoices: list[Truth], gen: Generator, page_markers: bool = True) -> tuple[bytes, list[tuple[int, int]]]:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    ranges, page = [], 1
    for t in invoices:
        n = _draw_invoice(c, t, gen.supplier_of(t), page_markers)
        ranges.append((page, page + n - 1))
        page += n
    c.save()
    return buf.getvalue(), ranges


def degrade(img: np.ndarray, level: str, rng: random.Random) -> np.ndarray:
    """Simulate a scan: rotation, blur, noise, contrast loss, JPEG artefacts."""
    angle = rng.uniform(-1.5, 1.5) if level == "light" else rng.uniform(-3.5, 3.5)
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    out = cv2.warpAffine(img, m, (w, h), borderValue=255)
    k = 3 if level == "light" else 5
    out = cv2.GaussianBlur(out, (k, k), 0)
    sigma = 8 if level == "light" else 22
    noise = np.random.default_rng(rng.randint(0, 10**6)).normal(0, sigma, out.shape)
    out = np.clip(out.astype(np.float32) * (0.95 if level == "light" else 0.85) + 10 + noise, 0, 255).astype(np.uint8)
    q = 70 if level == "light" else 35
    ok, enc = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(enc, cv2.IMREAD_GRAYSCALE)


def rasterize(pdf_bytes: bytes, dpi: int) -> list[np.ndarray]:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    out = []
    for p in doc:
        pix = p.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        out.append(np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy())
    return out


def images_to_pdf(imgs: list[np.ndarray]) -> bytes:
    doc = pymupdf.open()
    for img in imgs:
        ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        page = doc.new_page(width=W, height=H)
        page.insert_image(page.rect, stream=enc.tobytes())
    return doc.tobytes()


def to_png(img: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, format="PNG")
    return buf.getvalue()


def to_tiff(imgs: list[np.ndarray]) -> bytes:
    frames = [Image.fromarray(i) for i in imgs]
    buf = io.BytesIO()
    frames[0].save(buf, format="TIFF", save_all=True, append_images=frames[1:], compression="tiff_lzw")
    return buf.getvalue()


EXCEL_HEADER = ["Invoice No", "Invoice Date", "Supplier", "Customer", "Description", "Qty", "Unit Price",
                "Line Amount", "Tax", "Total", "Currency"]


def excel_rows(t: Truth, total_override: str | None = None) -> list[list]:
    rows = []
    for li in t.line_items:
        rows.append([t.invoice_number, t.invoice_date, t.supplier_name, t.buyer_name, li.description,
                     float(li.quantity), float(li.unit_price), float(li.amount), float(t.tax),
                     float(total_override or t.printed_total or t.total), t.currency])
    return rows


# --- dataset --------------------------------------------------------------------------------------

def build(out: Path, seed: int, n_single: int = 40, big_pages: int = 1000) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    gen = Generator(seed)
    rng = gen.rng
    manifest: dict = {"seed": seed, "files": []}
    k = 0

    def new_truth(n_lines=None) -> Truth:
        nonlocal k
        t = gen.invoice(n_lines)
        k += 1
        t.invoice_id = f"inv{k:04d}"
        return t

    def add_file(name: str, data: bytes, kind: str, invoices: list[Truth], ranges, expect_error=None, extra=None):
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(data)
        manifest["files"].append({
            "file": name, "kind": kind, "expect_error": expect_error,
            "invoices": [{**asdict(t), "pages": list(r)} for t, r in zip(invoices, ranges, strict=True)],
            **(extra or {}),
        })

    plant_cycle = ["wrong_total", "line_math", "missing_number", "missing_date"]

    # 1. Clean text PDFs, one invoice each; every 5th has a planted error. A few are multi-page.
    singles = []
    for i in range(n_single):
        t = new_truth(rng.randint(25, 40) if i % 13 == 6 else None)
        if i % 5 == 2:
            gen.plant(t, plant_cycle[(i // 5) % len(plant_cycle)])
        pdf, ranges = render_pdf([t], gen)
        add_file(f"pdf/{t.invoice_id}.pdf", pdf, "text_pdf", [t], ranges)
        singles.append(t)

    # 2. Scans of separate invoices at two degradation levels, as PDF, PNG and multi-frame TIFF.
    for level in ("light", "heavy"):
        for j in range(8):
            t = new_truth(rng.randint(1, 5))
            if j == 3:
                gen.plant(t, "wrong_total")
            pdf, ranges = render_pdf([t], gen)
            imgs = [degrade(im, level, rng) for im in rasterize(pdf, 200 if level == "light" else 150)]
            fmt = ["pdf", "png", "tiff", "pdf"][j % 4]
            name = f"scan_{level}/{t.invoice_id}.{fmt}"
            data = images_to_pdf(imgs) if fmt == "pdf" else to_png(imgs[0]) if fmt == "png" else to_tiff(imgs)
            add_file(name, data, f"scan_{level}", [t], ranges)

    # 3. A batch PDF of 12 invoices (some multi-page) WITHOUT page markers: segmentation must use other signals.
    batch = [new_truth(rng.randint(20, 30) if i in (3, 8) else None) for i in range(12)]
    pdf, ranges = render_pdf(batch, gen, page_markers=False)
    add_file("batch/batch_12_invoices.pdf", pdf, "batch_pdf", batch, ranges)

    # 4. Duplicates: two invoices re-sent as a separate file (same content, different bytes).
    for t in singles[:2]:
        dup = Truth(**{**asdict(t), "line_items": [Line(**asdict(li)) for li in t.line_items]})
        dup.invoice_id = t.invoice_id + "_dup"
        dup.planted = [*t.planted, "duplicate"]
        pdf, ranges = render_pdf([dup], gen)
        add_file(f"duplicates/{dup.invoice_id}.pdf", pdf + b"\n% resent\n", "text_pdf", [dup], ranges,
                 extra={"duplicate_of": t.invoice_id})

    # 5. Spreadsheet export of 15 single-PDF invoices; 3 planted total mismatches vs the PDF.
    export = [t for t in singles if t.invoice_number][:15]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "AP Export"
    ws.append(["Accounts payable export", "", "generated 2026-12-01"])
    ws.append([])
    ws.append(EXCEL_HEADER)
    xl_truth = []
    for i, t in enumerate(export):
        override = None
        tt = Truth(**{**asdict(t), "line_items": [Line(**asdict(li)) for li in t.line_items]})
        tt.invoice_id = t.invoice_id + "_xlsx"
        if i % 5 == 1:
            override = str(q2(Decimal(t.printed_total or t.total) + Decimal("25.00")))
            tt.planted = [*tt.planted, "cross_mismatch"]
            tt.printed_total = override
        for row in excel_rows(t, override):
            ws.append(row)
        xl_truth.append(tt)
    buf = io.BytesIO()
    wb.save(buf)
    add_file("spreadsheets/ap_export.xlsx", buf.getvalue(), "xlsx", xl_truth, [(1, 1)] * len(xl_truth))

    # CSV (semicolon, cp1252) for the scanned invoices' sibling records: no mismatches.
    csv_truth = [new_truth() for _ in range(5)]
    lines = [";".join(EXCEL_HEADER)]
    for t in csv_truth:
        for r in excel_rows(t):
            lines.append(";".join(str(v) for v in r))
    add_file("spreadsheets/ledger.csv", ("\n".join(lines) + "\n").encode("cp1252", "replace"), "csv", csv_truth,
             [(1, 1)] * len(csv_truth))

    # 6. Broken files: each must fail with the right typed error and never crash a worker.
    good = render_pdf([new_truth()], gen)[0]
    enc = pymupdf.open(stream=good, filetype="pdf").tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                                                            owner_pw="o", user_pw="u")
    broken = {
        "broken/truncated.pdf": (good[: len(good) // 3], "CORRUPT"),
        "broken/encrypted.pdf": (enc, "ENCRYPTED"),
        "broken/empty.csv": (b"", "EMPTY"),
        "broken/not_really.pdf": (to_png(np.full((50, 50), 255, np.uint8)), "UNSUPPORTED"),
        "broken/garbage.xlsx": (b"PK\x03\x04" + bytes(rng.randrange(256) for _ in range(400)), "CORRUPT"),
        "broken/blank_page.pdf": (pymupdf.open().tobytes() if False else _blank_pdf(), "EMPTY"),
    }
    for name, (data, code) in broken.items():
        add_file(name, data, "broken", [], [], expect_error=code)

    # 7. The 1,000-page PDF: many invoices of 1-4 pages until the page budget is used.
    if big_pages:
        big, pages = [], 0
        while True:
            n_lines = rng.choice([3, 6, 10, 18, 30, 50, 70])
            est = max(1, -(-n_lines // 22))
            if pages + est > big_pages:
                break
            big.append(new_truth(n_lines))
            pages += est
        pdf, ranges = render_pdf(big, gen)
        add_file(f"big/big_{big_pages}_pages.pdf", pdf, "big_pdf", big, ranges, extra={"page_count": ranges[-1][1]})

    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def _blank_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    return doc.tobytes()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="eval/data")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--singles", type=int, default=40)
    ap.add_argument("--big-pages", type=int, default=1000)
    a = ap.parse_args()
    m = build(Path(a.out), a.seed, a.singles, a.big_pages)
    n_inv = sum(len(f["invoices"]) for f in m["files"])
    print(f"{len(m['files'])} files, {n_inv} invoices -> {a.out}")
