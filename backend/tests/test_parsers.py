import pytest

from app.core.errors import DocError, ErrorCode
from app.parsers import parse_file, sniff
from app.parsers.detect import safe_filename
from app.parsers.spreadsheet import detect_header_row
from tests import factories as f


def parse(data: bytes, name: str):
    return parse_file(data, sniff(data, name))


# --- detection -----------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "data,name,kind,fmt",
    [
        (f.text_pdf(["hello world " * 5]), "a.pdf", "pdf", "pdf"),
        (f.png("x"), "a.png", "image", "png"),
        (f.multipage_tiff(["a", "b"]), "a.tiff", "image", "tiff"),
        (f.xlsx(), "a.xlsx", "spreadsheet", "xlsx"),
        (f.csv_bytes(), "a.csv", "spreadsheet", "csv"),
    ],
)
def test_sniff_detects_real_type(data, name, kind, fmt):
    t = sniff(data, name)
    assert (t.kind, t.fmt) == (kind, fmt)


def test_sniff_rejects_extension_mismatch():
    with pytest.raises(DocError) as e:
        sniff(f.png("x"), "invoice.pdf")
    assert e.value.code == ErrorCode.UNSUPPORTED


def test_sniff_rejects_disallowed_extension():
    with pytest.raises(DocError) as e:
        sniff(b"MZ\x90\x00", "evil.exe")
    assert e.value.code == ErrorCode.UNSUPPORTED


def test_sniff_empty():
    with pytest.raises(DocError) as e:
        sniff(b"", "a.pdf")
    assert e.value.code == ErrorCode.EMPTY


def test_safe_filename_strips_paths():
    assert safe_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert safe_filename("C:\\Users\\x\\inv.pdf") == "inv.pdf"


# --- PDF ------------------------------------------------------------------------------------------

def test_text_pdf_uses_text_layer():
    pages = parse(f.text_pdf([f.INVOICE_A, f.INVOICE_B]), "a.pdf")
    assert [p.method for p in pages] == ["text_layer", "text_layer"]
    assert "INV-1001" in pages[0].text and "GX-2002" in pages[1].text


def test_mixed_pdf_ocrs_only_scanned_pages():
    import pymupdf

    mixed = pymupdf.open(stream=f.text_pdf([f.INVOICE_A]), filetype="pdf")
    mixed.insert_pdf(pymupdf.open(stream=f.scanned_pdf([f.INVOICE_B]), filetype="pdf"))
    pages = parse(mixed.tobytes(), "mixed.pdf")
    assert [p.method for p in pages] == ["text_layer", "ocr"]
    assert "GX-2002" in pages[1].text
    assert pages[1].ocr_confidence > 0.8


def test_encrypted_pdf():
    with pytest.raises(DocError) as e:
        parse(f.encrypted_pdf(), "a.pdf")
    assert e.value.code == ErrorCode.ENCRYPTED


def test_corrupt_pdf():
    with pytest.raises(DocError) as e:
        parse(b"%PDF-1.7\n garbage garbage", "a.pdf")
    assert e.value.code in (ErrorCode.CORRUPT, ErrorCode.EMPTY)


def test_blank_pdf_is_empty():
    import pymupdf

    doc = pymupdf.open()
    doc.new_page()
    with pytest.raises(DocError) as e:
        parse(doc.tobytes(), "blank.pdf")
    assert e.value.code == ErrorCode.EMPTY


# --- images ---------------------------------------------------------------------------------------

def test_multipage_tiff_reads_every_frame():
    pages = parse(f.multipage_tiff(["Invoice No: AAA-111 total 10.00", "Invoice No: BBB-222 total 20.00"]),
                  "scan.tif")
    assert len(pages) == 2
    assert "AAA-111" in pages[0].text and "BBB-222" in pages[1].text


def test_corrupt_image():
    with pytest.raises(DocError) as e:
        parse(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50, "a.png")
    assert e.value.code == ErrorCode.CORRUPT


# --- spreadsheets ---------------------------------------------------------------------------------

def test_xlsx_detects_header_below_title_rows():
    pages = parse(f.xlsx(), "a.xlsx")
    assert len(pages) == 1
    meta = pages[0].meta
    assert meta["header"][0] == "Invoice No"
    assert meta["header_row"] == 3
    assert len(meta["rows"]) == 3
    assert meta["row_numbers"][0] == 4


def test_csv_detects_delimiter_and_encoding():
    rows = [r[:] for r in f.INVOICE_ROWS]
    rows[1][2] = "Café Société"
    pages = parse(f.csv_bytes(rows, delimiter=";", encoding="cp1252"), "a.csv")
    assert pages[0].meta["delimiter"] == ";"
    assert "Café Société" in pages[0].text


def test_corrupt_xlsx():
    data = f.xlsx()
    broken = data[:200] + b"\x00" * 300 + data[500:]
    with pytest.raises(DocError) as e:
        parse(broken, "a.xlsx")
    assert e.value.code == ErrorCode.CORRUPT


def test_empty_csv():
    with pytest.raises(DocError) as e:
        parse(b"\n\n", "a.csv")
    assert e.value.code == ErrorCode.EMPTY


def test_header_row_none_when_no_header():
    assert detect_header_row([["1", "2"], ["3", "4"]]) == -1
