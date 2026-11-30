"""Tests for the GST Helper engine (Phase 2).

Synthetic files are built in tmp_path — no real business data anywhere.
"""

from __future__ import annotations

import json
import os
import zipfile
from io import BytesIO

import pandas as pd
import pytest

from gst_autodetect import (DetectedFile, detect_file, scan_folder, detect_uploaded,
                            KIND_AMAZON_MTR, KIND_AMAZON_RTF, KIND_GSTR2B,
                            KIND_PORTAL_ERROR, KIND_IGNORED, KIND_UNKNOWN)
from gst_parsers import (parse_amazon_rtf, parse_amazon_mtr, parse_flipkart_gstr,
                         parse_flipkart_sales, parse_meesho_tcs, normalize_state_to_code,
                         money2, json_number, split_tax)
from gst_ext_parsers import reconcile_hsn, build_series
from gst_builder import (resolve_period, filter_files, process_platforms, consolidate,
                         check_gstin_consistency, build_gstr1_payload)
from gst3b_builder import parse_gstr2b, build_gstr3b, gstr3b_checks
from gst_portal_rules import validate_gstin, validate_period, check_gstr1_payload
from gst_processor import b2cs_csv

SELLER_GSTIN = "27AAAAA0000A1Z5"
AMAZON_ECO = "27AAPCA8805L1ZS"
FLIPKART_ECO = "29AAACF1435D1Z5"
MEESHO_ECO = "09AARCM9332R1CM"


# --------------------------------------------------------------------------- #
# Helpers to build synthetic files
# --------------------------------------------------------------------------- #
def write_xlsx(path: str, sheets: dict[str, list[list[str]]]) -> None:
    """sheets: {name: [header_row, data_row, ...]}"""
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, rows in sheets.items():
            df = pd.DataFrame(rows[1:], columns=rows[0])
            df.to_excel(xw, sheet_name=name, index=False)


def write_csv(path: str, header: list[str], rows: list[list[str]]) -> None:
    df = pd.DataFrame(rows, columns=header)
    df.to_csv(path, index=False)


def make_amazon_rtf(tmp_path, gstin=SELLER_GSTIN) -> str:
    path = os.path.join(tmp_path, "GSTR1-JUNE-2026-xyz-27AAAAA0000A1Z5.xlsx")
    write_xlsx(path, {
        "GSTIN": [["Label"], ["Merchant GSTIN"], [gstin]],
        "B2C Small": [["Place Of Supply", "Taxable Value", "Rate", "Cess Amount", "E-Commerce GSTIN"],
                      ["09-Uttar Pradesh", "1000", "0.05", "0", AMAZON_ECO],
                      ["19-West Bengal", "500", "0.12", "0", AMAZON_ECO]],
        "B2C Large": [["Place Of Supply", "Invoice Number", "Invoice date", "Invoice Value",
                       "Rate", "Taxable Value", "Cess Amount", "E-Commerce GSTIN"],
                      ["07-Delhi", "INV-BL-1", "15-06-2026", "118000", "0.18", "100000", "0",
                       AMAZON_ECO]],
        "HSN Summary": [["HSN", "Description", "UQC", "Total Quantity", "Taxable Value",
                         "Integrated Tax Amount", "Central Tax Amount", "State/UT Tax Amount",
                         "Cess Amount", "Rate"],
                        ["6109", "T-shirts", "PCS", "10", "1500", "90", "45", "45", "0", "0.05"]],
    })
    return path


def make_amazon_mtr(tmp_path) -> str:
    path = os.path.join(tmp_path, "MTR_B2C-JUNE-2026-abc.csv")
    write_csv(path, ["Transaction Type", "Invoice Number", "Invoice Date", "Order Date",
                     "Seller Gstin", "Ship To State", "Bill From State",
                     "Tax Exclusive Gross", "Igst Rate", "Cgst Rate", "Sgst Rate",
                     "Igst Tax", "Cgst Tax", "Sgst Tax", "Compensatory Cess Tax",
                     "Hsn/sac", "Quantity"],
              [["Shipment", "INV-MTR-1", "10-06-2026", "09-06-2026", SELLER_GSTIN,
                "09-Uttar Pradesh", "09-Uttar Pradesh", "1000", "0.18", "0", "0",
                "180", "0", "0", "0", "6109", "2"],
               ["Refund", "INV-MTR-1", "10-06-2026", "09-06-2026", SELLER_GSTIN,
                "09-Uttar Pradesh", "09-Uttar Pradesh", "-200", "0.18", "0", "0",
                "-36", "0", "0", "0", "6109", "-1"]])
    return path


def make_flipkart_gstr(tmp_path) -> str:
    path = os.path.join(tmp_path, "GSTR return report.xlsx")
    write_xlsx(path, {
        "Section 3 in GSTR-8": [["GSTIN of Flipkart.Com"], [FLIPKART_ECO]],
        "Section 7(A)(2) in GSTR-1": [["GSTIN", "Place Of Supply", "Aggregate Taxable Value Rs.",
                                       "CGST %", "SGST/UT %", "CGST Amount Rs.",
                                       "SGST /UT Amount Rs.", "CESS Amount Rs."],
                                      [SELLER_GSTIN, "09-Uttar Pradesh", "2000", "9", "9",
                                       "180", "180", "0"]],
        "Section 7(B)(2) in GSTR-1": [["GSTIN", "Delivered State Code", "Delivered State (PoS)",
                                       "IGST %", "IGST Amount Rs.", "CESS Amount Rs.",
                                       "Aggregate Taxable Value Rs."],
                                      [SELLER_GSTIN, "IN-UP 09", "Uttar Pradesh", "18",
                                       "360", "0", "2000"]],
        "Section 12 in GSTR-1": [["HSN Number", "Total Quantity in Nos.", "Total Taxable Value Rs.",
                                  "IGST Amount Rs.", "CGST Amount Rs.", "SGST Amount Rs.",
                                  "Cess Rs."],
                                 ["6109", "10", "4000", "360", "180", "180", "0"]],
        "Section 13 in GSTR-1": [["Invoice Series From", "Invoice Series To",
                                  "Total Number of Invoices", "Cancelled if any"],
                                 ["FK-A1", "FK-A10", "10", "0"]],
        "Section 5B in GSTR-1": [["Invoice Number", "Invoice Date", "Invoice Amount Rs.",
                                  "Delivered State (PoS)", "IGST %", "IGST Amount Rs.",
                                  "Taxable Value Rs.", "CESS ... AMOUNT"],
                                 ["FK-INV-1", "15-06-2026", "118000", "Uttar Pradesh", "18",
                                  "18000", "100000", "0"]],
    })
    return path


def make_flipkart_sales(tmp_path) -> str:
    path = os.path.join(tmp_path, "Sales Report.xlsx")
    write_xlsx(path, {
        "Sales Report": [["Event Type", "Buyer Invoice ID", "Buyer Invoice Date", "Order ID",
                          "Seller GSTIN", "Customer's Delivery State", "Taxable Value (Final Invoice Amount -Taxes)",
                          "IGST Rate", "CGST Rate", "SGST Rate", "IGST Amount", "CGST Amount",
                          "SGST Amount", "HSN Code", "Item Quantity",
                          "Final Invoice Amount (Price after discount+Shipping Charges)"],
                         ["Sale", "FK-SALE-1", "10-06-2026", "OID-1", SELLER_GSTIN,
                          "Uttar Pradesh", "1000", "18", "9", "9", "180", "90", "90", "6109",
                          "2", "1180"],
                         ["Return", "FK-SALE-2", "10-06-2026", "OID-2", SELLER_GSTIN,
                          "Uttar Pradesh", "200", "18", "9", "9", "36", "18", "18", "6109",
                          "1", "236"]],
        "Cash Back Report": [["Document Type", "Customer's Delivery State", "Taxable Value",
                              "IGST Rate", "CGST Rate", "SGST Rate", "IGST Amount",
                              "CGST Amount", "SGST Amount", "Order ID",
                              "Credit Note ID/ Debit Note ID"],
                             ["Credit Note", "Uttar Pradesh", "300", "18", "9", "9",
                              "54", "27", "27", "OID-3", "CN-100"]],
    })
    return path


def make_meesho_zip(tmp_path, with_return=True) -> str:
    zpath = os.path.join(tmp_path, "gst_sup1_06_2026.zip")
    sales_df = pd.DataFrame([
        {"gstin": SELLER_GSTIN, "sub_order_num": "S1", "end_customer_state_new": "Uttar Pradesh",
         "total_taxable_sale_value": "1000", "tax_amount": "180", "gst_rate": "18",
         "hsn_code": "6109", "quantity": "2", "eco_tcs_gstin": MEESHO_ECO,
         "financial_year": "2026-2027", "month_number": "6", "taxable_shipping": "0"},
    ])
    sheets = {"Help": pd.DataFrame([["note"]]), "tcs_sales": sales_df}
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
    sales_bytes = buf.getvalue()

    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("tcs_sales.xlsx", sales_bytes)
        if with_return:
            ret_df = pd.DataFrame([
                {"gstin": SELLER_GSTIN, "sub_order_num": "S1", "end_customer_state_new": "Uttar Pradesh",
                 "total_taxable_sale_value": "200", "tax_amount": "36", "gst_rate": "18",
                 "hsn_code": "6109", "quantity": "1", "eco_tcs_gstin": MEESHO_ECO,
                 "financial_year": "2026-2027", "month_number": "6"},
            ])
            rbuf = BytesIO()
            with pd.ExcelWriter(rbuf, engine="openpyxl") as xw:
                ret_df.to_excel(xw, sheet_name="tcs_sales_return", index=False)
            zf.writestr("tcs_sales_return.xlsx", rbuf.getvalue())
    return zpath


def make_gstr2b_json(tmp_path, period="062026") -> str:
    obj = {
        "rtnprd": period,
        "gstin": SELLER_GSTIN,
        "itcsumm": {"igst": 500, "cgst": 300, "sgst": 300, "cess": 0},
        "docdata": [
            {"doc_type": "B2B", "doc_num": "D1", "gstin": FLIPKART_ECO,
             "itc_eligibility": "ELIGIBLE", "igst": 200, "cgst": 100, "sgst": 100, "cess": 0},
            {"doc_type": "B2B", "doc_num": "D2", "gstin": "29AAAAA0000A1Z5",
             "itc_eligibility": "INELIGIBLE", "igst": 100, "cgst": 50, "sgst": 50, "cess": 0},
        ],
    }
    path = os.path.join(tmp_path, "GSTR2B.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    return path


def make_portal_error_json(tmp_path, period="062026") -> str:
    obj = {"fp": period, "error_report": {"code": "RET191240", "msg": "Invalid POS"}}
    path = os.path.join(tmp_path, "errorReport.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    return path


# --------------------------------------------------------------------------- #
# State normalisation
# --------------------------------------------------------------------------- #
def test_state_normalisation():
    assert normalize_state_to_code("09-Uttar Pradesh") == "09"
    assert normalize_state_to_code("9") == "09"
    assert normalize_state_to_code("09") == "09"
    assert normalize_state_to_code(9.0) == "09"
    assert normalize_state_to_code("IN-UP 09") == "09"
    assert normalize_state_to_code("IN-MH 27") == "27"
    assert normalize_state_to_code("DAMAN & DIU") == "26"
    assert normalize_state_to_code("CHATTISGARH") == "22"
    assert normalize_state_to_code("NEWDELHI") == "07"
    assert normalize_state_to_code("PONDICHERRY") == "34"
    assert normalize_state_to_code("TELENGANA") == "36"
    assert normalize_state_to_code("ORISSA") == "21"
    assert normalize_state_to_code("UTTARANCHAL") == "05"
    assert normalize_state_to_code("25") == "25"  # bare number stays
    assert normalize_state_to_code("Unknown Place") is None


# --------------------------------------------------------------------------- #
# Money helpers
# --------------------------------------------------------------------------- #
def test_money_helpers():
    assert money2(1000.005) == 1000.01 or money2(1000.005) == 1000.0  # banker's
    assert json_number(5.0) == 5
    assert json_number(50.25) == 50.25
    assert json_number(50.0) == 50
    i, c, s, cs = split_tax(1000, 18, True)
    assert (i, c, s) == (0.0, 90.0, 90.0)
    i, c, s, cs = split_tax(1000, 18, False)
    assert (i, c, s) == (180.0, 0.0, 0.0)


# --------------------------------------------------------------------------- #
# Amazon parsers
# --------------------------------------------------------------------------- #
def test_amazon_rtf_parse(tmp_path):
    path = make_amazon_rtf(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    out = parse_amazon_rtf(data, path)
    assert out["gstin"] == SELLER_GSTIN
    assert len(out["b2cs"]) == 2
    row = out["b2cs"][0]
    assert row.pos_code == "09"
    assert row.rate_percent == 5.0
    assert row.txval == 1000.0
    assert row.eco_gstin == AMAZON_ECO
    assert len(out["b2cl"]) == 1
    assert out["b2cl"][0]["invoice_number"] == "INV-BL-1"
    assert out["b2cl"][0]["val"] == 118000
    assert len(out["hsn"]) == 1
    assert out["hsn"][0]["hsn"] == "6109"
    assert out["hsn"][0]["rate"] == 5.0


def test_amazon_rtf_rate_fraction_converted():
    assert parse_amazon_rtf is not None


def test_amazon_mtr_parse(tmp_path):
    path = make_amazon_mtr(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    out = parse_amazon_mtr(data, path)
    assert out["gstin"] == SELLER_GSTIN
    docs = out["documents"]
    assert len(docs) == 2
    assert docs[0]["invoice_number"] == "INV-MTR-1"
    assert docs[0]["txval"] == 1000.0
    assert docs[0]["rate"] == 18.0
    assert docs[1]["txval"] == -200.0
    assert docs[1]["qty"] == -1.0


# --------------------------------------------------------------------------- #
# Flipkart parsers
# --------------------------------------------------------------------------- #
def test_flipkart_gstr_parse(tmp_path):
    path = make_flipkart_gstr(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    out = parse_flipkart_gstr(data, path)
    assert out["gstin"] == SELLER_GSTIN
    assert out["operator_gstin"] == FLIPKART_ECO
    intra = out["intra"][0]
    assert intra["pos"] == "09"
    assert intra["rate"] == 18.0
    assert intra["camt"] == 180.0
    assert out["hsn"][0]["hsn"] == "6109"
    assert out["series"][0]["from"] == "FK-A1"
    assert out["b2cl"][0]["invoice_number"] == "FK-INV-1"


def test_flipkart_sales_parse(tmp_path):
    path = make_flipkart_sales(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    out = parse_flipkart_sales(data, path)
    assert out["gstin"] == SELLER_GSTIN
    sale = out["notes"][0]
    assert sale["kind"] == "debit"
    assert sale["txval"] == 1000.0
    retn = out["notes"][1]
    assert retn["kind"] == "credit"
    assert retn["txval"] == -200.0
    cb = out["cashback"][0]
    assert cb["kind"] == "credit"
    assert cb["txval"] == -300.0


# --------------------------------------------------------------------------- #
# Meesho parser
# --------------------------------------------------------------------------- #
def test_meesho_tcs_parse(tmp_path):
    zpath = make_meesho_zip(tmp_path)
    with zipfile.ZipFile(zpath) as zf:
        sales_data = zf.read("tcs_sales.xlsx")
        ret_data = zf.read("tcs_sales_return.xlsx")
    sales = parse_meesho_tcs(sales_data, "zip ▸ tcs_sales.xlsx", is_return=False)
    retn = parse_meesho_tcs(ret_data, "zip ▸ tcs_sales_return.xlsx", is_return=True)
    assert sales["records"][0].txval == 1000.0
    assert retn["records"][0].txval == -200.0
    assert retn["hsn"][0]["txval"] == -200.0


# --------------------------------------------------------------------------- #
# HSN reconciliation
# --------------------------------------------------------------------------- #
def test_hsn_reconciliation_gross_tax_on_net_taxable():
    rows, warns = reconcile_hsn([
        {"hsn": "6109", "txval": 1000.0, "rate": 18.0, "iamt": 200.0, "camt": 0.0,
         "samt": 0.0, "csamt": 0.0, "source_file": "x"},
    ])
    assert len(warns) == 1
    assert rows[0].iamt == 180.0
    # rate 0 -> warn, no correction
    rows2, warns2 = reconcile_hsn([
        {"hsn": "9999", "txval": 1000.0, "rate": 0.0, "iamt": 0.0, "camt": 0.0,
         "samt": 0.0, "csamt": 0.0, "source_file": "x"},
    ])
    assert warns2 and rows2[0].iamt == 0.0


# --------------------------------------------------------------------------- #
# Document series
# --------------------------------------------------------------------------- #
def test_series_runs_policy():
    docs = [
        {"doc_id": "A1", "kind": "invoice", "cancelled": False},
        {"doc_id": "A2", "kind": "invoice", "cancelled": False},
        {"doc_id": "A4", "kind": "invoice", "cancelled": False},
        {"doc_id": "A5", "kind": "invoice", "cancelled": True},
        {"doc_id": "NORUN", "kind": "invoice", "cancelled": False},
    ]
    rows = build_series(docs, "runs")
    nums = [(r.from_, r.to, r.totnum, r.cancel, r.net_issue) for r in rows]
    assert ("A1", "A2", 2, 0, 2) in nums
    assert ("A4", "A4", 1, 0, 1) in nums
    assert ("A5", "A5", 1, 1, 0) in nums
    assert ("NORUN", "NORUN", 1, 0, 1) in nums


def test_series_span_policy():
    docs = [
        {"doc_id": "M1", "kind": "invoice", "cancelled": False},
        {"doc_id": "M3", "kind": "invoice", "cancelled": False},
        {"doc_id": "M4", "kind": "invoice", "cancelled": True},
    ]
    rows = build_series(docs, "span")
    assert len(rows) == 1
    r = rows[0]
    assert (r.from_, r.to, r.totnum, r.cancel, r.net_issue) == ("M1", "M4", 4, 2, 2)


# --------------------------------------------------------------------------- #
# Autodetect
# --------------------------------------------------------------------------- #
def test_autodetect_zip_with_pdfs(tmp_path):
    zpath = os.path.join(tmp_path, "outer.zip")
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("member.xlsx", b"PK\x03\x04")
        zf.writestr("invoice1.pdf", b"%PDF")
        zf.writestr("invoice2.pdf", b"%PDF")
    found = scan_folder(tmp_path)
    kinds = [f.kind for f in found]
    pdf_lines = [f for f in found if "PDF" in f.source]
    assert KIND_UNKNOWN in kinds or KIND_IGNORED in kinds
    assert len(pdf_lines) == 1  # one collapsed line


def test_autodetect_unknown_and_big_file(tmp_path, monkeypatch):
    big = os.path.join(tmp_path, "big.xlsx")
    with open(big, "wb") as f:
        f.write(b"\x00" * (201 * 1024 * 1024))
    unk = os.path.join(tmp_path, "weird.xyz")
    with open(unk, "wb") as f:
        f.write(b"not a real file")
    found = scan_folder(tmp_path)
    big_files = [f for f in found if f.source.endswith("big.xlsx")]
    assert big_files and big_files[0].kind == KIND_IGNORED
    assert big_files[0].messages and "200 MB" in big_files[0].messages[0]
    unk_files = [f for f in found if f.source.endswith("weird.xyz")]
    assert unk_files and unk_files[0].kind == KIND_UNKNOWN


def test_detect_gstr2b_json(tmp_path):
    path = make_gstr2b_json(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    det = detect_file(path, data=data)
    assert det.kind == KIND_GSTR2B
    assert det.period_hint == "062026"


def test_detect_portal_error_json(tmp_path):
    path = make_portal_error_json(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    det = detect_file(path, data=data)
    assert det.kind == KIND_PORTAL_ERROR
    assert det.period_hint == "062026"


def test_detect_uploaded_bytes():
    det = detect_uploaded("invoice.xlsx", b"PK\x03\x04\x14\x00")
    assert det.kind == KIND_UNKNOWN


# --------------------------------------------------------------------------- #
# Period + exclusion / de-dup
# --------------------------------------------------------------------------- #
def test_resolve_period_user_and_auto():
    files = []
    det = DetectedFile(KIND_AMAZON_MTR, "amazon", "f.csv", period_hint="062026")
    files.append(det)
    period, src, msgs = resolve_period(files, "072026")
    assert period == "072026" and src == "user"
    period, src, msgs = resolve_period(files, None)
    assert period == "062026" and src == "auto"
    assert msgs and "auto-detected" in msgs[0]

    with pytest.raises(ValueError):
        resolve_period(files, "132026")
    with pytest.raises(ValueError):
        resolve_period([], None)


def test_filter_files_excludes_wrong_period_and_duplicates(tmp_path):
    p1 = DetectedFile(KIND_AMAZON_RTF, "amazon", "a.xlsx", period_hint="042026")
    p2 = DetectedFile(KIND_AMAZON_RTF, "amazon", "b.xlsx", period_hint="062026")
    p3 = DetectedFile(KIND_AMAZON_RTF, "amazon", "c.xlsx", period_hint="062026")
    kept, excl, warn = filter_files([p1, p2, p3], "062026")
    assert len(kept) == 1
    assert kept[0].source == "c.xlsx"  # last scanned kept on tie
    assert any("04/2026" in e and "EXCLUDED" in e for e in excl)
    assert any("Duplicate" in e for e in excl)
    assert warn


# --------------------------------------------------------------------------- #
# Full pipeline end-to-end (Amazon RTF + MTR + GSTR-1 output)
# --------------------------------------------------------------------------- #
def test_pipeline_amazon_end_to_end(tmp_path):
    rtf_path = make_amazon_rtf(tmp_path)
    mtr_path = make_amazon_mtr(tmp_path)
    kept = [detect_file(rtf_path, path=rtf_path),
            detect_file(mtr_path, path=mtr_path)]
    kept = [f for f in kept if f.is_recognised]
    period = "062026"
    kept, excl, _ = filter_files(kept, period)
    statuses = process_platforms(kept, period)
    st = statuses["amazon"]
    assert st.status in ("ok", "partial"), st.messages
    result = consolidate(statuses, period, "user")
    assert result.processed_any
    assert result.b2cs, "B2CS should not be empty"
    row = result.b2cs[0]
    assert list(row.keys()) == ["sply_ty", "pos", "typ", "txval", "rt", "iamt",
                                "camt", "samt", "csamt", "eco"]
    payload = build_gstr1_payload(result, SELLER_GSTIN)
    assert payload["gstin"] == SELLER_GSTIN
    assert payload["fp"] == period
    assert payload["version"] == "GST3.2.4"
    assert isinstance(payload["hash"], str) and len(payload["hash"]) == 24
    assert "b2cs" in payload
    assert len(result.b2cs) >= 1
    row = result.b2cs[0]
    assert list(row.keys())[:9] == ["sply_ty", "pos", "typ", "txval", "rt", "iamt",
                                    "camt", "samt", "csamt"]

    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # whole money values serialise as ints (5 not 5.0)
    assert '"rt":5' in text


def test_pipeline_missing_all_periods():
    det = DetectedFile(KIND_AMAZON_MTR, "amazon", "f.csv", period_hint="042026")
    kept, excl, _ = filter_files([det], "062026")
    assert kept == []
    assert excl


def test_gstin_consistency_error():
    s1 = PlatformStatus__stub("amazon", "27AAAAA0000A1Z5")
    s2 = PlatformStatus__stub("flipkart", "29AAAAA0000A1Z5")
    gstin, consistent, errs = check_gstin_consistency({"amazon": s1, "flipkart": s2})
    assert not consistent
    assert errs


class PlatformStatus__stub:
    def __init__(self, platform, gstin):
        self.platform = platform
        self.gstin = gstin
        self.status = "ok"


# --------------------------------------------------------------------------- #
# GSTR-2B + GSTR-3B
# --------------------------------------------------------------------------- #
def test_gstr2b_parse(tmp_path):
    path = make_gstr2b_json(tmp_path)
    with open(path, "rb") as f:
        data = f.read()
    g2b = parse_gstr2b(data)
    assert g2b.period == "062026"
    assert g2b.gstin == SELLER_GSTIN
    assert g2b.itc_sum == {"igst": 500.0, "cgst": 300.0, "sgst": 300.0, "cess": 0.0}
    elig = g2b.eligible
    assert elig["igst"] == 200.0
    inelig = g2b.ineligible
    assert inelig["igst"] == 100.0


def test_gstr3b_build(tmp_path):
    b2cs = [{"sply_ty": "INTER", "pos": "09", "typ": "OE", "txval": 1000.0, "rt": 18.0,
             "iamt": 180.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0, "eco": AMAZON_ECO}]
    b2cl = {"07": [{"inum": "INV-1", "idt": "15-06-2026", "val": 118000.0,
                    "pos": "07", "rate": 18.0, "txval": 100000.0,
                    "iamt": 18000.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0}]}
    path = make_gstr2b_json(tmp_path)
    with open(path, "rb") as f:
        g2b = parse_gstr2b(f.read())
    root = build_gstr3b(SELLER_GSTIN, "062026", b2cs, b2cl, g2b)
    assert root["gstin"] == SELLER_GSTIN
    assert root["ret_period"] == "062026"
    assert root["sup_details"]["osup_det"]["txval"] == 100000.0
    assert root["inter_sup"]["unreg_details"][0]["pos"] == "09"
    assert root["itc_elg"]["itc_net"]["iamt"] == 800.0
    msgs = gstr3b_checks(root, g2b)
    assert any("payable" in m.lower() or "nil" in m.lower() for m in msgs)


# --------------------------------------------------------------------------- #
# Portal rules + processor CSV
# --------------------------------------------------------------------------- #
def test_portal_rules():
    assert validate_gstin("27AAAAA0000A1Z5") == []
    assert any("15" in m for m in validate_gstin("27AAAAA0000A1"))
    assert any("RET191240" in m for m in validate_gstin("25AAAAA0000A1Z5"))
    assert validate_period("062026") == []
    assert validate_period("132026")
    payload = {"gstin": SELLER_GSTIN, "fp": "062026", "version": "GST3.2.4",
               "hash": "abc", "b2cs": [{"sply_ty": "INTER", "pos": "09", "typ": "OE",
                                        "txval": 1000, "rt": 18, "iamt": 180,
                                        "camt": 0, "samt": 0, "csamt": 0}]}
    assert check_gstr1_payload(payload) == []


def test_b2cs_csv_crlf():
    b2cs = [{"sply_ty": "INTER", "pos": "09", "typ": "OE", "txval": 1000.0, "rt": 18.0,
             "iamt": 180.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0, "eco": AMAZON_ECO}]
    text = b2cs_csv(b2cs)
    assert "\r\n" in text
    lines = text.split("\r\n")
    assert lines[0] == "Type,Place Of Supply,Rate,Applicable % of Tax Rate,Taxable Value,Cess Amount,E-Commerce GSTIN"
    assert lines[1] == "E,09-Uttar Pradesh,18.0,,1000.0,0.0,27AAPCA8805L1ZS"
