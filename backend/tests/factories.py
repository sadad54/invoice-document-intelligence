"""Build test files in memory: text PDFs, scanned PDFs, images, workbooks, broken files."""

import io

import numpy as np
import openpyxl
import pymupdf
from PIL import Image

INVOICE_A = """ACME Supplies Ltd
12 Harbour Road, Leeds
INVOICE
Invoice No: INV-1001
Invoice Date: 2026-03-14
Bill To: Northwind Traders
Description            Qty   Unit Price   Amount
Steel bolts M8         100   0.25         25.00
Copper wire 2mm        10    4.50         45.00
Subtotal: 70.00
Tax (20%): 14.00
Total: 84.00
Currency: GBP
Page 1 of 1"""

INVOICE_B = """Globex Corporation
INVOICE
Invoice No: GX-2002
Invoice Date: 2026-04-02
Description            Qty   Unit Price   Amount
Consulting hours       8     120.00       960.00
Subtotal: 960.00
Tax: 96.00
Total: 1056.00
Currency: USD
Page 1 of 1"""


def text_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 60), text, fontsize=10, fontname="cour")
    return doc.tobytes()


def render_page_image(text: str, dpi: int = 150) -> np.ndarray:
    pdf = pymupdf.open(stream=text_pdf([text]), filetype="pdf")
    pix = pdf[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()


def scanned_pdf(pages: list[str], dpi: int = 150) -> bytes:
    """PDF whose pages are images only (no text layer), like a scanner produces."""
    doc = pymupdf.open()
    for text in pages:
        img = render_page_image(text, dpi)
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, format="PNG")
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=buf.getvalue())
    return doc.tobytes()


def png(text: str) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(render_page_image(text)).save(buf, format="PNG")
    return buf.getvalue()


def multipage_tiff(texts: list[str]) -> bytes:
    frames = [Image.fromarray(render_page_image(t)) for t in texts]
    buf = io.BytesIO()
    frames[0].save(buf, format="TIFF", save_all=True, append_images=frames[1:])
    return buf.getvalue()


def encrypted_pdf() -> bytes:
    doc = pymupdf.open(stream=text_pdf(["secret"]), filetype="pdf")
    return doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")


INVOICE_ROWS = [
    ["Invoice No", "Invoice Date", "Supplier", "Description", "Qty", "Unit Price", "Amount", "Tax", "Total",
     "Currency"],
    ["INV-1001", "2026-03-14", "ACME Supplies Ltd", "Steel bolts M8", 100, 0.25, 25.00, 14.00, 84.00, "GBP"],
    ["INV-1001", "2026-03-14", "ACME Supplies Ltd", "Copper wire 2mm", 10, 4.50, 45.00, 14.00, 84.00, "GBP"],
    ["GX-2002", "2026-04-02", "Globex Corporation", "Consulting hours", 8, 120.00, 960.00, 96.00, 1056.00, "USD"],
]


def xlsx(rows: list[list] = INVOICE_ROWS, title_rows: int = 2) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoices"
    for _ in range(title_rows):  # title block above the real header row
        ws.append(["Monthly invoice export"] if _ == 0 else [])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def xls(rows: list[list] = INVOICE_ROWS) -> bytes:
    """Legacy Excel 97-2003 (.xls, BIFF8) workbook."""
    import xlwt

    wb = xlwt.Workbook()
    ws = wb.add_sheet("Invoices")
    ws.write(0, 0, "Legacy export")
    for r, row in enumerate(rows, start=2):
        for c, v in enumerate(row):
            ws.write(r, c, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(rows: list[list] = INVOICE_ROWS, delimiter: str = ";", encoding: str = "cp1252") -> bytes:
    lines = [delimiter.join(str(c) for c in r) for r in rows]
    return ("\n".join(lines) + "\n").encode(encoding)
