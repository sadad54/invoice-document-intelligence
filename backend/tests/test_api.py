import io

import openpyxl
import pytest

from app.core.errors import DocError, ErrorCode
from tests import factories as f
from tests.conftest import upload


def results(client, doc_id):
    r = client.get(f"/documents/{doc_id}/results")
    assert r.status_code == 200, r.text
    return r.json()


def status(client, doc_id):
    return client.get(f"/documents/{doc_id}/status").json()


def rules_of(inv):
    return sorted(e["rule"] for e in inv["validation_errors"])


# --- upload, status, results ----------------------------------------------------------------------

def test_health(client):
    body = client.get("/health").json()
    assert body["checks"]["database"] == "ok"


def test_auth_required(client):
    r = client.get("/documents", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


def test_upload_multiple_and_process(client):
    out = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])), ("b.pdf", f.text_pdf([f.INVOICE_B])))
    assert all(r["accepted"] for r in out)
    st = status(client, out[0]["document_id"])
    assert st["document"]["status"] == "needs_review"  # finished; one record awaits review
    assert st["progress"] == 1.0
    assert [j["stage"] for j in st["jobs"]] == ["parse", "extract"]
    assert all(j["status"] == "succeeded" for j in st["jobs"])

    res = results(client, out[0]["document_id"])
    inv = res["invoices"][0]
    assert inv["invoice_number"] == "INV-1001"
    assert inv["total"] == "84.00"
    assert inv["fields"]["total"]["evidence"] == {"text": "Total: 84.00", "page": 1}
    assert len(inv["line_items"]) == 2
    assert inv["review_status"] == "needs_review"  # mock supplier confidence is low (0.5) -> review


def test_duplicate_file_is_not_reprocessed(client):
    data = f.text_pdf([f.INVOICE_A])
    first = upload(client, ("a.pdf", data))[0]
    second = upload(client, ("copy.pdf", data))[0]
    assert second["duplicate"] is True
    assert second["document_id"] == first["document_id"]
    assert len(client.get("/documents").json()) == 1


def test_rejected_files_are_reported_per_file(client):
    out = upload(client, ("ok.pdf", f.text_pdf([f.INVOICE_A])), ("evil.exe", b"MZ"), ("fake.pdf", f.png("x")))
    assert [r["accepted"] for r in out] == [True, False, False]
    assert out[1]["error_code"] == "UNSUPPORTED" and out[2]["error_code"] == "UNSUPPORTED"


def test_upload_size_limit(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    out = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))
    assert out[0]["error_code"] == "TOO_LARGE"


def test_no_raw_paths_in_responses(client):
    doc_id = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    from app.core.config import get_settings

    body = client.get(f"/documents/{doc_id}/results").text + client.get(f"/documents/{doc_id}/status").text
    assert str(get_settings().storage_dir) not in body
    assert "sha256" not in body


# --- failure handling -----------------------------------------------------------------------------

@pytest.mark.parametrize("name,data,code", [
    ("enc.pdf", f.encrypted_pdf(), "ENCRYPTED"),
    ("bad.pdf", b"%PDF-1.4\n%%garbage", "CORRUPT"),
])
def test_bad_files_fail_cleanly(client, name, data, code):
    doc_id = upload(client, (name, data))[0]["document_id"]
    st = status(client, doc_id)
    assert st["document"]["status"] == "failed"
    assert st["document"]["error_code"] in (code, "EMPTY")
    assert st["jobs"][0]["status"] == "failed"  # non-retryable: no pointless retries
    assert st["jobs"][0]["attempts"] == 1


def test_llm_timeout_retries_then_dead_letters_then_manual_retry(client, monkeypatch):
    from app.extract import llm as llm_mod
    from app.pipeline import stages

    calls = {"n": 0}

    class Flaky(llm_mod.MockLlmClient):
        def complete_json(self, *a, **k):
            calls["n"] += 1
            raise DocError(ErrorCode.LLM_TIMEOUT, "simulated timeout")

    monkeypatch.setattr(stages, "get_llm_client", lambda: Flaky())
    doc_id = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    st = status(client, doc_id)
    extract_job = st["jobs"][1]
    assert extract_job["status"] == "dead"
    assert extract_job["attempts"] == 3
    assert extract_job["error_code"] == "LLM_TIMEOUT"
    assert st["document"]["status"] == "failed"

    monkeypatch.setattr(stages, "get_llm_client", lambda: llm_mod.MockLlmClient())
    r = client.post(f"/jobs/{extract_job['id']}/retry")
    assert r.status_code == 200
    st = status(client, doc_id)
    assert st["document"]["status"] in ("completed", "needs_review")
    assert len(results(client, doc_id)["invoices"]) == 1


def test_retry_rejects_running_or_succeeded_job(client):
    doc_id = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    job_id = status(client, doc_id)["jobs"][0]["id"]
    assert client.post(f"/jobs/{job_id}/retry").status_code == 409


# --- segmentation, validation, duplicates, cross-verification -------------------------------------

def test_multi_invoice_pdf_is_split(client):
    doc_id = upload(client, ("batch.pdf", f.text_pdf([f.INVOICE_A, f.INVOICE_B, f.INVOICE_A.replace(
        "INV-1001", "INV-1002")])))[0]["document_id"]
    invs = results(client, doc_id)["invoices"]
    assert [i["invoice_number"] for i in invs] == ["INV-1001", "GX-2002", "INV-1002"]
    assert [(i["page_start"], i["page_end"]) for i in invs] == [(1, 1), (2, 2), (3, 3)]


def test_planted_wrong_total_is_flagged(client):
    bad = f.INVOICE_A.replace("Total: 84.00", "Total: 94.00")
    inv = results(client, upload(client, ("bad.pdf", f.text_pdf([bad])))[0]["document_id"])["invoices"][0]
    assert "total_math" in rules_of(inv)
    assert inv["review_status"] == "needs_review"


def test_duplicate_invoice_across_pdfs(client):
    upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))
    second = upload(client, ("a-resent.pdf", f.text_pdf([f.INVOICE_A + "\n(resent)"])))[0]
    inv = results(client, second["document_id"])["invoices"][0]
    assert "duplicate_invoice" in rules_of(inv)


def test_cross_verification_pdf_vs_pdf(client):
    first = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    changed = f.INVOICE_A.replace("Total: 84.00", "Total: 85.00")
    second = upload(client, ("a-copy.pdf", f.text_pdf([changed])))[0]["document_id"]
    inv = results(client, second)["invoices"][0]
    assert {"duplicate_invoice", "cross_source_mismatch"} <= set(rules_of(inv))
    assert [e["field"] for e in inv["validation_errors"] if e["rule"] == "cross_source_mismatch"] == ["total"]
    original = results(client, first)["invoices"][0]
    assert "cross_source_mismatch" in rules_of(original)  # mirrored onto the first copy
    assert "duplicate_invoice" not in rules_of(original)


def test_cross_verification_pdf_vs_excel(client):
    pdf_doc = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    rows = [r[:] for r in f.INVOICE_ROWS]
    rows[1][8] = rows[2][8] = 88.00  # Excel says 88.00, PDF says 84.00
    xls_doc = upload(client, ("export.xlsx", f.xlsx(rows)))[0]["document_id"]

    xls_inv = next(i for i in results(client, xls_doc)["invoices"] if i["invoice_number"] == "INV-1001")
    mism = [e for e in xls_inv["validation_errors"] if e["rule"] == "cross_source_mismatch"]
    assert [e["field"] for e in mism] == ["total"]
    assert mism[0]["details"]["other_filename"] == "a.pdf"

    pdf_inv = results(client, pdf_doc)["invoices"][0]
    assert "cross_source_mismatch" in rules_of(pdf_inv)  # mirrored onto the PDF record
    assert pdf_inv["review_status"] == "needs_review"
    assert client.get(f"/documents/{pdf_doc}/status").json()["document"]["status"] == "needs_review"


def test_cross_verification_agreement_is_recorded(client):
    upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))
    xls_doc = upload(client, ("export.xlsx", f.xlsx()))[0]["document_id"]
    inv = next(i for i in results(client, xls_doc)["invoices"] if i["invoice_number"] == "INV-1001")
    assert "cross_verified" in rules_of(inv)


def test_xls_upload(client):
    doc_id = upload(client, ("legacy.xls", f.xls()))[0]["document_id"]
    invs = results(client, doc_id)["invoices"]
    assert [i["invoice_number"] for i in invs] == ["INV-1001", "GX-2002"]
    assert invs[0]["total"] == "84.00" and len(invs[0]["line_items"]) == 2


def test_csv_upload(client):
    doc_id = upload(client, ("export.csv", f.csv_bytes()))[0]["document_id"]
    assert [i["invoice_number"] for i in results(client, doc_id)["invoices"]] == ["INV-1001", "GX-2002"]


# --- corrections and review -----------------------------------------------------------------------

def test_correction_revalidates_and_is_audited(client):
    bad = f.INVOICE_A.replace("Total: 84.00", "Total: 94.00")
    doc_id = upload(client, ("bad.pdf", f.text_pdf([bad])))[0]["document_id"]
    inv = results(client, doc_id)["invoices"][0]

    r = client.patch(f"/invoices/{inv['id']}", json={"fields": {"total": "84.00", "supplier_name": "ACME Supplies Ltd"},
                                                     "user": "alice"})
    assert r.status_code == 200, r.text
    after = r.json()
    assert "total_math" not in rules_of(after)
    assert after["fields"]["total"]["evidence"]["text"] == "manual correction"
    assert after["review_status"] == "corrected"
    log = {c["field"]: c for c in after["corrections"]}
    assert log["total"]["old_value"]["value"] == "94.00" and log["total"]["new_value"]["value"] == "84.00"
    assert log["total"]["user"] == "alice"
    assert status(client, doc_id)["document"]["status"] == "completed"


def test_correction_rejects_invalid_values(client):
    doc_id = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    inv = results(client, doc_id)["invoices"][0]
    assert client.patch(f"/invoices/{inv['id']}", json={"fields": {"total": "lots"}}).status_code == 422
    assert client.patch(f"/invoices/{inv['id']}", json={"fields": {"hacker": "x"}}).status_code == 422


def test_review_queue_and_approve(client):
    doc_id = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    queue_ = client.get("/review-queue").json()
    assert len(queue_) == 1 and queue_[0]["errors"]
    inv_id = results(client, doc_id)["invoices"][0]["id"]
    r = client.patch(f"/invoices/{inv_id}", json={"approve": True})
    assert r.json()["review_status"] == "approved"
    assert client.get("/review-queue").json() == []


def test_line_item_replacement(client):
    doc_id = upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])))[0]["document_id"]
    inv = results(client, doc_id)["invoices"][0]
    lines = [{"description": "Steel bolts M8", "quantity": "100", "unit_price": "0.25", "amount": "30.00"},
             {"description": "Copper wire 2mm", "quantity": "10", "unit_price": "4.50", "amount": "45.00"}]
    after = client.patch(f"/invoices/{inv['id']}", json={"line_items": lines}).json()
    assert "line_math" in rules_of(after)
    assert after["corrections"][-1]["field"] == "line_items"


# --- search ---------------------------------------------------------------------------------------

def test_search_keyword_filters_and_number(client):
    upload(client, ("a.pdf", f.text_pdf([f.INVOICE_A])), ("b.pdf", f.text_pdf([f.INVOICE_B])))
    hits = client.get("/search", params={"q": "copper wire"}).json()
    assert hits["results"][0]["invoice"]["invoice_number"] == "INV-1001"
    assert hits["results"][0]["keyword_rank"] == 1

    by_number = client.get("/search", params={"q": "GX-2002"}).json()
    assert by_number["results"][0]["invoice"]["invoice_number"] == "GX-2002"

    filtered = client.get("/search", params={"supplier": "globex"}).json()
    assert [h["invoice"]["invoice_number"] for h in filtered["results"]] == ["GX-2002"]

    ranged = client.get("/search", params={"min_total": "100", "from": "2026-04-01"}).json()
    assert [h["invoice"]["invoice_number"] for h in ranged["results"]] == ["GX-2002"]


def test_original_file_served(client):
    data = f.text_pdf([f.INVOICE_A])
    doc_id = upload(client, ("a.pdf", data))[0]["document_id"]
    r = client.get(f"/documents/{doc_id}/file")
    assert r.status_code == 200 and r.content == data
    assert r.headers["content-type"] == "application/pdf"


def test_encrypted_xlsx_detected(client):
    # An OLE container holding an EncryptedPackage stream is how Excel stores password-protected files.
    fake = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64 + "EncryptedPackage".encode("utf-16-le") + b"\x00" * 64
    out = upload(client, ("locked.xlsx", fake))
    assert out[0]["error_code"] == "ENCRYPTED"


def test_workbook_with_two_sheets(client):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "March"
    for r in f.INVOICE_ROWS[:3]:
        ws.append(r)
    ws2 = wb.create_sheet("April")
    for r in [f.INVOICE_ROWS[0], f.INVOICE_ROWS[3]]:
        ws2.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    invs = results(client, upload(client, ("two.xlsx", buf.getvalue()))[0]["document_id"])["invoices"]
    assert sorted((i["sheet_name"], i["invoice_number"]) for i in invs) == [("April", "GX-2002"), ("March", "INV-1001")]
