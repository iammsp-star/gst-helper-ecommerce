"""gst_parsers.py — state normalisation, TaxRecord, per-platform parsers and
the consolidation of platform records."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Any

import pandas as pd


# --------------------------------------------------------------------------- #
# Money helpers
# --------------------------------------------------------------------------- #
def money2(value: float) -> float:
    return round(float(value), 2)


def json_number(value: float) -> int | float:
    """Write a number as int when whole, else float with max 2 decimals."""
    v = round(float(value), 2)
    if v == int(v):
        return int(v)
    return v


def split_tax(txval: float, rate: float, intra: bool) -> tuple[float, float, float, float]:
    """Split tax into igst/cgst/sgst/cess (cess always 0 here)."""
    txval = money2(txval)
    tax = money2(txval * rate / 100.0)
    if intra:
        cgst = tax / 2.0
        sgst = tax - cgst  # SGST gets the rounding residue
        return 0.0, money2(cgst), money2(sgst), 0.0
    return money2(tax), 0.0, 0.0, 0.0


# --------------------------------------------------------------------------- #
# State / place-of-supply normalisation
# --------------------------------------------------------------------------- #
_ISO_CODES = {
    "IN-AP": 37, "IN-AR": 12, "IN-AS": 18, "IN-BR": 10, "IN-CT": 22, "IN-CG": 22,
    "IN-CH": 4, "IN-DL": 7, "IN-GA": 30, "IN-GJ": 24, "IN-HR": 6, "IN-HP": 2,
    "IN-JK": 1, "IN-JH": 20, "IN-KA": 29, "IN-KL": 32, "IN-LA": 38, "IN-LD": 31,
    "IN-MP": 23, "IN-MH": 27, "IN-MN": 14, "IN-ML": 17, "IN-MZ": 15, "IN-NL": 13,
    "IN-OR": 21, "IN-OD": 21, "IN-PY": 34, "IN-PB": 3, "IN-RJ": 8, "IN-SK": 11,
    "IN-TN": 33, "IN-TG": 36, "IN-TS": 36, "IN-TR": 16, "IN-UP": 9, "IN-UT": 5,
    "IN-UK": 5, "IN-WB": 19, "IN-AN": 35, "IN-DH": 26, "IN-DN": 26, "IN-DD": 26,
}

_STATE_NAMES: dict[str, str] = {}
for _name, _code in [
    ("Jammu & Kashmir", "01"), ("Himachal Pradesh", "02"), ("Punjab", "03"),
    ("Chandigarh", "04"), ("Uttarakhand", "05"), ("Haryana", "06"), ("Delhi", "07"),
    ("Rajasthan", "08"), ("Uttar Pradesh", "09"), ("Bihar", "10"), ("Sikkim", "11"),
    ("Arunachal Pradesh", "12"), ("Nagaland", "13"), ("Manipur", "14"),
    ("Mizoram", "15"), ("Tripura", "16"), ("Meghalaya", "17"), ("Assam", "18"),
    ("West Bengal", "19"), ("Jharkhand", "20"), ("Odisha", "21"),
    ("Chhattisgarh", "22"), ("Madhya Pradesh", "23"), ("Gujarat", "24"),
    ("Daman & Diu", "26"), ("Dadra & Nagar Haveli and Daman & Diu", "26"),
    ("Maharashtra", "27"), ("Karnataka", "29"), ("Goa", "30"), ("Lakshadweep", "31"),
    ("Kerala", "32"), ("Tamil Nadu", "33"), ("Puducherry", "34"),
    ("Andaman & Nicobar Islands", "35"), ("Telangana", "36"), ("Andhra Pradesh", "37"),
    ("Ladakh", "38"), ("Other Territory", "97"),
]:
    _key = re.sub(r"[^A-Z0-9]", "", _name.upper())
    _STATE_NAMES[_key] = _code

# Common variants / misspellings.
for _key, _code in [
    ("CHATTISGARH", "22"), ("CHATISHGARH", "22"), ("UTTARANCHAL", "05"),
    ("ORISSA", "21"), ("NEWDELHI", "07"), ("NCTOFDELHI", "07"),
    ("PONDICHERRY", "34"), ("PUDDUCHERRY", "34"), ("PUDUCHERRY", "34"),
    ("TELENGANA", "36"), ("TELANGANA", "36"), ("JAMMUANDKASHMIR", "01"),
    ("ANDAMANNICOBARISLANDS", "35"), ("ANDAMAN AND NICOBAR", "35"),
    ("DAMANDIU", "26"), ("DAMANANDDIU", "26"), ("DADRANAGARHAVELI", "26"),
    ("DADRAANDNAGARHAVELI", "26"), ("DNHDD", "26"), ("DNHANDDD", "26"),
    ("DAMAN AND DIU", "26"), ("DADRA AND NAGAR HAVELI", "26"),
    ("OTHERTERRITORY", "97"), ("OTHER TERRITORY", "97"),
]:
    _STATE_NAMES[_key] = _code


def _norm_name(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def normalize_state_to_code(value: Any) -> str | None:
    """Return a 2-digit GST state code, or None if unresolvable."""
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None

    # 1. Bare number: 9 / "09" / 9.0
    m = re.fullmatch(r"(\d+)(?:\.0+)?", s)
    if m:
        code = int(m.group(1))
        if 1 <= code <= 38:
            return f"{code:02d}"

    # 2. Leading code: "09-Uttar Pradesh"
    m = re.match(r"^(\d{1,2})[-/\s_]+(.+)$", s)
    if m:
        code = int(m.group(1))
        rest = m.group(2).strip()
        if 1 <= code <= 38:
            return f"{code:02d}"
        # retired code: try the name after it; else map retired code
        by_name = _lookup_name(rest)
        if by_name:
            return by_name
        if code == 25:
            return "26"
        if code == 28:
            return "37"
        return None

    # 3. ISO codes as Flipkart prints them: IN-UP 09 etc.
    upper = s.upper()
    if upper in _ISO_CODES:
        return f"{_ISO_CODES[upper]:02d}"
    m = re.match(r"^(IN-[A-Z]{2})\s+(\d{1,2})$", upper)
    if m and m.group(1) in _ISO_CODES:
        return f"{_ISO_CODES[m.group(1)]:02d}"

    # 4. Name lookup.
    by_name = _lookup_name(s)
    if by_name:
        return by_name
    return None


def _lookup_name(value: str) -> str | None:
    key = _norm_name(value)
    if not key:
        return None
    # Drop leading THE / STATE OF / UT OF / UNION TERRITORY OF.
    for prefix in ("UNIONTERRITORYOF", "UTOF", "STATEOF", "THE"):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    return _STATE_NAMES.get(key)


# --------------------------------------------------------------------------- #
# Tax record
# --------------------------------------------------------------------------- #
@dataclass
class TaxRecord:
    platform: str
    pos_code: str
    rate_percent: float
    txval: float
    iamt: float
    camt: float
    samt: float
    csamt: float
    eco_gstin: str = ""
    invoice_number: str | None = None
    invoice_date: str | None = None
    hsn: str | None = None
    uqc: str = "PCS"
    qty: float | None = None
    cancelled: bool = False
    doc_kind: str | None = None
    source_file: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Excel reading helpers
# --------------------------------------------------------------------------- #
def _collapse_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [re.sub(r"\s+", " ", str(c)).strip() for c in df.columns]
    return df


def _find_header_row(xl: pd.ExcelFile, sheet: str, labels: list[str],
                     max_rows: int = 15) -> int | None:
    for start in range(0, max_rows):
        try:
            df = pd.read_excel(xl, sheet_name=sheet, header=start, nrows=0, dtype=str)
        except Exception:
            continue
        cols = [re.sub(r"\s+", " ", str(c)).strip() for c in df.columns]
        if all(any(lbl.lower() in c.lower() for c in cols) for lbl in labels):
            return start
    return None


def _read_sheet(xl: pd.ExcelFile, sheet: str, header_row: int) -> pd.DataFrame:
    df = pd.read_excel(xl, sheet_name=sheet, header=header_row, dtype=str)
    df = _collapse_columns(df)
    df = df.dropna(axis=1, how="all")
    df = df.dropna(axis=0, how="all")
    return df


def _first_cell_value(df: pd.DataFrame, label: str) -> str | None:
    for col in df.columns:
        if label.lower() in col.lower():
            for val in df[col]:
                if pd.notna(val) and str(val).strip() != "":
                    return str(val).strip()
    return None


# --------------------------------------------------------------------------- #
# Amazon RTF (Ready-to-File .xlsx)
# --------------------------------------------------------------------------- #
def parse_amazon_rtf(data: bytes, source: str) -> dict[str, Any]:
    """Parse an Amazon GST Ready-to-File workbook.

    Returns dict with keys: gstin, b2cs (list[TaxRecord]), b2cl (list[dict]),
    hsn (list[dict]), messages (list[str]).
    """
    messages: list[str] = []
    xl = pd.ExcelFile(io.BytesIO(data))

    # Seller GSTIN: sheet "GSTIN", cell "Merchant GSTIN", value below it.
    gstin = ""
    if "GSTIN" in xl.sheet_names:
        gst_df = pd.read_excel(xl, sheet_name="GSTIN", header=None, dtype=str)
        for i in range(len(gst_df)):
            for j in range(len(gst_df.columns)):
                cell = gst_df.iat[i, j]
                if pd.notna(cell) and "merchant gstin" in str(cell).lower():
                    below = gst_df.iat[i + 1, j] if i + 1 < len(gst_df) else None
                    if pd.notna(below):
                        gstin = str(below).strip()
                    break
            if gstin:
                break
    if len(gstin) != 15:
        messages.append("Merchant GSTIN not found or not 15 chars in the GSTIN sheet — "
                        "layout may have changed, do NOT file.")

    result: dict[str, Any] = {"gstin": gstin, "b2cs": [], "b2cl": [], "hsn": [],
                              "messages": messages}

    # B2C Small -> B2CS.
    if "B2C Small" in xl.sheet_names:
        header_row = _find_header_row(xl, "B2C Small",
                                      ["Place Of Supply", "Taxable Value", "Rate",
                                       "Cess Amount", "E-Commerce GSTIN"])
        if header_row is None:
            messages.append("B2C Small header row not found — layout may have changed, do NOT file.")
        else:
            df = _read_sheet(xl, "B2C Small", header_row)
            result["b2cs"] = _amazon_b2c_small_rows(df, source)
    else:
        messages.append("B2C Small sheet missing — B2CS cannot be built.")

    # B2C Large -> B2CL.
    if "B2C Large" in xl.sheet_names:
        header_row = _find_header_row(xl, "B2C Large",
                                      ["Place Of Supply", "Invoice Number", "Invoice date",
                                       "Invoice Value", "Rate", "Taxable Value",
                                       "Cess Amount", "E-Commerce GSTIN"])
        if header_row is None:
            messages.append("B2C Large header row not found — layout may have changed, do NOT file.")
        else:
            df = _read_sheet(xl, "B2C Large", header_row)
            result["b2cl"] = _amazon_b2c_large_rows(df, source)
    else:
        messages.append("B2C Large sheet missing — Table 5 B2CL invoices missing.")

    # HSN Summary.
    if "HSN Summary" in xl.sheet_names:
        header_row = _find_header_row(xl, "HSN Summary",
                                      ["HSN", "Taxable Value", "Rate"])
        if header_row is None:
            messages.append("HSN Summary header row not found — layout may have changed, do NOT file.")
        else:
            df = _read_sheet(xl, "HSN Summary", header_row)
            result["hsn"] = _amazon_hsn_rows(df, source)

    return result


def _to_float(value: Any) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _amazon_b2c_small_rows(df: pd.DataFrame, source: str) -> list[TaxRecord]:
    out: list[TaxRecord] = []
    for _, row in df.iterrows():
        pos = normalize_state_to_code(row.get("Place Of Supply"))
        if pos is None:
            continue
        txval = _to_float(row.get("Taxable Value"))
        rate_raw = _to_float(row.get("Rate"))
        rate = rate_raw * 100.0 if 0 < rate_raw <= 1 else rate_raw
        rate = money2(rate)
        cess = _to_float(row.get("Cess Amount"))
        iamt, camt, samt, _ = split_tax(txval, rate, _is_intra(pos, ""))
        eco = str(row.get("E-Commerce GSTIN") or "").strip() or "27AAPCA8805L1ZS"
        out.append(TaxRecord("amazon", pos, rate, txval, iamt, camt, samt, cess,
                             eco_gstin=eco, source_file=source))
    return out


def _amazon_b2c_large_rows(df: pd.DataFrame, source: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        pos = normalize_state_to_code(row.get("Place Of Supply"))
        if pos is None:
            continue
        inv = str(row.get("Invoice Number") or "").strip()
        dt = str(row.get("Invoice date") or "").strip()
        val = _to_float(row.get("Invoice Value"))
        rate_raw = _to_float(row.get("Rate"))
        rate = rate_raw * 100.0 if 0 < rate_raw <= 1 else rate_raw
        txval = _to_float(row.get("Taxable Value"))
        cess = _to_float(row.get("Cess Amount"))
        iamt, camt, samt, _ = split_tax(txval, rate, _is_intra(pos, ""))
        eco = str(row.get("E-Commerce GSTIN") or "").strip() or "27AAPCA8805L1ZS"
        out.append({"pos": pos, "invoice_number": inv, "invoice_date": _fmt_date(dt),
                    "val": money2(val), "rate": rate, "txval": money2(txval),
                    "iamt": money2(iamt), "camt": money2(camt), "samt": money2(samt),
                    "csamt": money2(cess), "etin": eco, "source_file": source})
    return out


def _amazon_hsn_rows(df: pd.DataFrame, source: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        hsn = str(row.get("HSN") or "").strip()
        if not hsn:
            continue
        out.append({
            "hsn": hsn,
            "desc": str(row.get("Description") or "").strip(),
            "uqc": str(row.get("UQC") or "PCS").strip() or "PCS",
            "qty": _to_float(row.get("Total Quantity")),
            "txval": money2(_to_float(row.get("Taxable Value"))),
            "iamt": money2(_to_float(row.get("Integrated Tax Amount"))),
            "camt": money2(_to_float(row.get("Central Tax Amount"))),
            "samt": money2(_to_float(row.get("State/UT Tax Amount"))),
            "csamt": money2(_to_float(row.get("Cess Amount"))),
            "rate": money2(_to_float(row.get("Rate")) * 100.0
                           if 0 < _to_float(row.get("Rate")) <= 1 else _to_float(row.get("Rate"))),
            "source_file": source,
        })
    return out


def _is_intra(pos_code: str, seller_gstin: str) -> bool:
    if not seller_gstin or len(seller_gstin) < 2:
        return False
    return pos_code == seller_gstin[:2]


def _fmt_date(value: str) -> str:
    if not value:
        return ""
    try:
        ts = pd.to_datetime(value, dayfirst=True, errors="coerce")
        if pd.isna(ts):
            return value
        return ts.strftime("%d-%m-%Y")
    except Exception:
        return value


# --------------------------------------------------------------------------- #
# Amazon MTR B2C (.csv)
# --------------------------------------------------------------------------- #
def parse_amazon_mtr(data: bytes, source: str, seller_gstin: str = "") -> dict[str, Any]:
    """Parse the Amazon MTR B2C CSV (invoice numbers; fallback values)."""
    messages: list[str] = []
    text = data.decode("utf-8-sig", errors="replace")
    df = pd.read_csv(io.StringIO(text), dtype=str)
    df.columns = [c.strip() for c in df.columns]

    required = {"Transaction Type", "Invoice Number"}
    if not required <= set(df.columns):
        return {"documents": [], "hsn": [], "messages": ["MTR missing required columns."],
                "gstin": ""}

    docs: list[dict[str, Any]] = []
    hsn_rows: dict[tuple[str, float], dict[str, Any]] = {}
    gstin = ""
    if "Seller Gstin" in df.columns:
        vals = df["Seller Gstin"].dropna().astype(str).str.strip()
        vals = vals[vals != ""]
        if not vals.empty:
            gstin = str(vals.mode().iloc[0])

    unknown_types: set[str] = set()
    for _, row in df.iterrows():
        ttype = str(row.get("Transaction Type") or "").strip()
        inv = str(row.get("Invoice Number") or "").strip()
        if not inv:
            continue
        igst = _to_float(row.get("Igst Rate"))
        cgst = _to_float(row.get("Cgst Rate"))
        sgst = _to_float(row.get("Sgst Rate"))
        rate = money2((igst + cgst + sgst) * 100.0)
        txval = _to_float(row.get("Tax Exclusive Gross"))
        iamt = _to_float(row.get("Igst Tax"))
        camt = _to_float(row.get("Cgst Tax"))
        samt = _to_float(row.get("Sgst Tax"))
        cess = _to_float(row.get("Compensatory Cess Tax"))
        hsn = str(row.get("Hsn/sac") or "").strip() or None
        bill_from = str(row.get("Bill From State") or "").strip() or None
        qty = _to_float(row.get("Quantity"))
        if txval < 0:
            qty = -abs(qty)

        if ttype == "Shipment":
            docs.append({"invoice_number": inv, "cancelled": False, "pos": bill_from,
                         "bill_from_state": bill_from,
                         "rate": rate, "txval": money2(txval), "iamt": money2(iamt),
                         "camt": money2(camt), "samt": money2(samt), "csamt": money2(cess),
                         "hsn": hsn, "qty": qty, "source_file": source})
        elif ttype == "Cancel":
            docs.append({"invoice_number": inv, "cancelled": True, "pos": bill_from,
                         "bill_from_state": bill_from,
                         "rate": rate, "txval": 0.0, "iamt": 0.0, "camt": 0.0,
                         "samt": 0.0, "csamt": 0.0, "hsn": hsn, "qty": 0.0,
                         "source_file": source})
        elif ttype == "Refund":
            docs.append({"invoice_number": inv, "cancelled": False, "pos": bill_from,
                         "bill_from_state": bill_from,
                         "rate": rate, "txval": money2(txval), "iamt": money2(iamt),
                         "camt": money2(camt), "samt": money2(samt), "csamt": money2(cess),
                         "hsn": hsn, "qty": qty, "source_file": source,
                         "is_refund": True})
        else:
            unknown_types.add(ttype)

    if unknown_types:
        messages.append(f"Unknown MTR transaction types ignored: {', '.join(sorted(unknown_types))}.")

    # HSN fallback grouping.
    for _, row in df.iterrows():
        hsn = str(row.get("Hsn/sac") or "").strip()
        rate_raw = _to_float(row.get("Igst Rate")) + _to_float(row.get("Cgst Rate")) + _to_float(row.get("Sgst Rate"))
        rate = money2(rate_raw * 100.0)
        val = _to_float(row.get("Tax Exclusive Gross"))
        if val == 0:
            continue
        key = (hsn or "UNKNOWN", rate)
        if key not in hsn_rows:
            hsn_rows[key] = {"hsn": hsn or None, "rate": rate, "txval": 0.0,
                             "iamt": 0.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0}
        hsn_rows[key]["txval"] = money2(hsn_rows[key]["txval"] + val)
        hsn_rows[key]["iamt"] = money2(hsn_rows[key]["iamt"] + iamt)
        hsn_rows[key]["camt"] = money2(hsn_rows[key]["camt"] + camt)
        hsn_rows[key]["samt"] = money2(hsn_rows[key]["samt"] + samt)
        hsn_rows[key]["csamt"] = money2(hsn_rows[key]["csamt"] + cess)

    hsn_list = list(hsn_rows.values())
    no_hsn = [r for r in hsn_list if r["hsn"] is None and r["txval"] != 0]
    if no_hsn:
        messages.append(f"{len(no_hsn)} HSN fallback row(s) have a value but no HSN — "
                        "review before filing.")

    return {"documents": docs, "hsn": hsn_list, "messages": messages, "gstin": gstin}


# --------------------------------------------------------------------------- #
# Flipkart GSTR return report (.xlsx)
# --------------------------------------------------------------------------- #
def parse_flipkart_gstr(data: bytes, source: str) -> dict[str, Any]:
    messages: list[str] = []
    xl = pd.ExcelFile(io.BytesIO(data))

    gstin = ""
    for sheet in ("Section 7(A)(2) in GSTR-1", "Section 7(B)(2) in GSTR-1"):
        if sheet in xl.sheet_names:
            df = _read_sheet(xl, sheet, 0)
            for col in df.columns:
                if col.strip().lower() == "gstin":
                    vals = df[col].dropna().astype(str).str.strip()
                    vals = vals[vals != ""]
                    if not vals.empty:
                        gstin = str(vals.mode().iloc[0])
                    break
        if gstin:
            break

    operator_gstin = ""
    if "Section 3 in GSTR-8" in xl.sheet_names:
        df = _read_sheet(xl, "Section 3 in GSTR-8", 0)
        for col in df.columns:
            if "gstin" in col.lower() and "flipkart" in col.lower():
                vals = df[col].dropna().astype(str).str.strip()
                vals = vals[vals != ""]
                if not vals.empty:
                    operator_gstin = str(vals.mode().iloc[0])
                break

    seller_state = ""
    intra_rows: list[dict[str, Any]] = []
    inter_rows: list[dict[str, Any]] = []

    if "Section 7(A)(2) in GSTR-1" in xl.sheet_names:
        df = _read_sheet(xl, "Section 7(A)(2) in GSTR-1", 0)
        seller_state = normalize_state_to_code(_first_cell_value(df, "Place Of Supply") or "")
        for _, row in df.iterrows():
            txval = _to_float(row.get("Aggregate Taxable Value Rs."))
            cgst_pct = _to_float(row.get("CGST %"))
            sgst_pct = _to_float(row.get("SGST/UT %"))
            rate = money2(cgst_pct + sgst_pct)
            cgst_amt = _to_float(row.get("CGST Amount Rs."))
            sgst_amt = _to_float(row.get("SGST /UT Amount Rs."))
            cess = _to_float(row.get("CESS Amount Rs."))
            intra_rows.append({"pos": seller_state or "", "rate": rate, "txval": money2(txval),
                               "iamt": 0.0, "camt": money2(cgst_amt), "samt": money2(sgst_amt),
                               "csamt": money2(cess), "source_file": source})

    if "Section 7(B)(2) in GSTR-1" in xl.sheet_names:
        df = _read_sheet(xl, "Section 7(B)(2) in GSTR-1", 0)
        for _, row in df.iterrows():
            pos = normalize_state_to_code(
                row.get("Delivered State Code") or row.get("Delivered State (PoS)") or "")
            txval = _to_float(row.get("Aggregate Taxable Value Rs."))
            rate = _to_float(row.get("IGST %"))
            iamt = _to_float(row.get("IGST Amount Rs."))
            cess = _to_float(row.get("CESS Amount Rs."))
            inter_rows.append({"pos": pos or "", "rate": rate, "txval": money2(txval),
                               "iamt": money2(iamt), "camt": 0.0, "samt": 0.0,
                               "csamt": money2(cess), "source_file": source})

    # HSN — Section 12.
    hsn_rows: list[dict[str, Any]] = []
    if "Section 12 in GSTR-1" in xl.sheet_names:
        df = _read_sheet(xl, "Section 12 in GSTR-1", 0)
        for _, row in df.iterrows():
            hsn = str(row.get("HSN Number") or "").strip()
            txval = _to_float(row.get("Total Taxable Value Rs."))
            if txval != 0 and not hsn:
                messages.append("Flipkart HSN row has a taxable value but no HSN — error.")
            iamt = _to_float(row.get("IGST Amount Rs."))
            camt = _to_float(row.get("CGST Amount Rs."))
            samt = _to_float(row.get("SGST Amount Rs."))
            cess = _to_float(row.get("Cess Rs."))
            tax = money2(iamt + camt + samt)
            rate = money2(tax / txval * 100.0) if txval else 0.0
            hsn_rows.append({"hsn": hsn or None, "uqc": "PCS",
                             "qty": _to_float(row.get("Total Quantity in Nos.")),
                             "txval": money2(txval), "iamt": money2(iamt),
                             "camt": money2(camt), "samt": money2(samt),
                             "csamt": money2(cess), "rate": rate,
                             "derived_rate": True, "source_file": source})

    # Series — Section 13.
    series_rows: list[dict[str, Any]] = []
    if "Section 13 in GSTR-1" in xl.sheet_names:
        df = _read_sheet(xl, "Section 13 in GSTR-1", 0)
        for _, row in df.iterrows():
            series_rows.append({"from": str(row.get("Invoice Series From") or "").strip(),
                                "to": str(row.get("Invoice Series To") or "").strip(),
                                "totnum": _to_float(row.get("Total Number of Invoices")),
                                "cancel": _to_float(row.get("Cancelled if any")),
                                "source_file": source})

    # B2CL — Section 5B.
    b2cl_rows: list[dict[str, Any]] = []
    if "Section 5B in GSTR-1" in xl.sheet_names:
        df = _read_sheet(xl, "Section 5B in GSTR-1", 0)
        cess_col = next((c for c in df.columns if "cess" in c.lower() and "amount" in c.lower()), None)
        for _, row in df.iterrows():
            pos = normalize_state_to_code(row.get("Delivered State (PoS)") or "")
            amt = _to_float(row.get("Invoice Amount Rs."))
            rate = _to_float(row.get("IGST %"))
            iamt = _to_float(row.get("IGST Amount Rs."))
            txval = _to_float(row.get("Taxable Value Rs."))
            cess = _to_float(row.get(cess_col)) if cess_col else 0.0
            b2cl_rows.append({"pos": pos or "", "invoice_number": str(row.get("Invoice Number") or "").strip(),
                              "invoice_date": _fmt_date(str(row.get("Invoice Date") or "")),
                              "val": money2(amt), "rate": rate, "txval": money2(txval),
                              "iamt": money2(iamt), "camt": 0.0, "samt": 0.0,
                              "csamt": money2(cess), "etin": operator_gstin,
                              "source_file": source})

    return {"gstin": gstin, "operator_gstin": operator_gstin, "intra": intra_rows,
            "inter": inter_rows, "hsn": hsn_rows, "series": series_rows,
            "b2cl": b2cl_rows, "messages": messages}


# --------------------------------------------------------------------------- #
# Flipkart Sales Report (.xlsx)
# --------------------------------------------------------------------------- #
def parse_flipkart_sales(data: bytes, source: str) -> dict[str, Any]:
    """Flipkart Sales Report: credit/debit-note series + fallback values."""
    messages: list[str] = []
    xl = pd.ExcelFile(io.BytesIO(data))
    if "Sales Report" not in xl.sheet_names:
        return {"messages": ["Flipkart Sales Report sheet missing."], "notes": [],
                "cashback": [], "gstin": ""}

    df = _read_sheet(xl, "Sales Report", 0)
    rate_col = next((c for c in df.columns if c.strip().lower().startswith("sgst rate")), None)
    amt_col = next((c for c in df.columns if c.strip().lower().startswith("sgst amount")), None)

    gstin = ""
    if "Seller GSTIN" in df.columns:
        vals = df["Seller GSTIN"].dropna().astype(str).str.strip()
        vals = vals[vals != ""]
        if not vals.empty:
            gstin = str(vals.mode().iloc[0])

    notes: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        event = str(row.get("Event Type") or "").strip()
        if event not in ("Sale", "Return"):
            messages.append(f"Unknown Flipkart event type: {event}.")
            continue
        inv = str(row.get("Buyer Invoice ID") or "").strip()
        if not inv:
            continue
        state = normalize_state_to_code(row.get("Customer's Delivery State") or "")
        txval = _to_float(row.get("Taxable Value (Final Invoice Amount -Taxes)"))
        rate = _to_float(row.get("IGST Rate"))
        if rate_col:
            rate = money2(_to_float(row.get(rate_col)) or rate)
        iamt = _to_float(row.get("IGST Amount"))
        camt = _to_float(row.get("CGST Amount"))
        samt = _to_float(row.get(amt_col)) if amt_col else 0.0
        final_amt = _to_float(row.get("Final Invoice Amount (Price after discount+Shipping Charges)"))
        hsn = str(row.get("HSN Code") or "").strip() or None
        qty = _to_float(row.get("Item Quantity"))
        if event == "Return":
            txval, iamt, camt, samt = -txval, -iamt, -camt, -samt
            qty = -abs(qty)
        notes.append({"kind": "credit" if event == "Return" else "debit",
                      "invoice_number": inv, "date": _fmt_date(str(row.get("Buyer Invoice Date") or "")),
                      "pos": state or "", "rate": rate, "txval": money2(txval),
                      "iamt": money2(iamt), "camt": money2(camt), "samt": money2(samt),
                      "csamt": 0.0, "hsn": hsn, "qty": qty, "final_amount": money2(final_amt),
                      "event": event, "source_file": source})

    # Cash Back Report.
    cashback: list[dict[str, Any]] = []
    if "Cash Back Report" in xl.sheet_names:
        cdf = _read_sheet(xl, "Cash Back Report", 0)
        doc_col = next((c for c in cdf.columns if "document type" in c.lower()), None)
        id_col = next((c for c in cdf.columns if "credit note id" in c.lower() or "debit note id" in c.lower()), None)
        for _, row in cdf.iterrows():
            dtype = str(row.get(doc_col) or "").strip() if doc_col else ""
            if dtype not in ("Credit Note", "Debit Note"):
                messages.append(f"Unknown Cash Back document type: {dtype} — error.")
                continue
            sign = -1 if dtype == "Credit Note" else 1
            state = normalize_state_to_code(row.get("Customer's Delivery State") or "")
            txval = _to_float(row.get("Taxable Value")) * sign
            rate = _to_float(row.get("IGST Rate"))
            iamt = _to_float(row.get("IGST Amount")) * sign
            camt = _to_float(row.get("CGST Amount")) * sign
            samt = _to_float(row.get("SGST Amount")) * sign
            order_id = str(row.get("Order ID") or "").strip()
            note_id = str(row.get(id_col) or "").strip() if id_col else ""
            cashback.append({"kind": "credit" if dtype == "Credit Note" else "debit",
                             "invoice_number": note_id or order_id, "date": "",
                             "pos": state or "", "rate": rate, "txval": money2(txval),
                             "iamt": money2(iamt), "camt": money2(camt), "samt": money2(samt),
                             "csamt": 0.0, "hsn": None, "qty": 0.0, "order_id": order_id,
                             "source_file": source})

    return {"gstin": gstin, "notes": notes, "cashback": cashback,
            "messages": messages}


# --------------------------------------------------------------------------- #
# Meesho TCS sales / returns
# --------------------------------------------------------------------------- #
def parse_meesho_tcs(data: bytes, source: str, is_return: bool) -> dict[str, Any]:
    """Meesho tcs_sales.xlsx / tcs_sales_return.xlsx (first non-Help sheet)."""
    messages: list[str] = []
    xl = pd.ExcelFile(io.BytesIO(data))
    sheet = next((s for s in xl.sheet_names if s.lower() != "help"), None)
    if sheet is None:
        return {"records": [], "hsn": [], "messages": ["Meesho file has no usable sheet."],
                "gstin": ""}

    df = pd.read_excel(xl, sheet_name=sheet, dtype=str)
    df.columns = [c.strip() for c in df.columns]
    needed = {"gstin", "sub_order_num", "end_customer_state_new", "total_taxable_sale_value"}
    missing = needed - set(df.columns)
    if missing:
        return {"records": [], "hsn": [], "messages": [f"Meesho sheet missing columns: {', '.join(sorted(missing))}."],
                "gstin": ""}

    gstin_vals = df["gstin"].dropna().astype(str).str.strip()
    gstin_vals = gstin_vals[gstin_vals != ""]
    gstin = str(gstin_vals.mode().iloc[0]) if not gstin_vals.empty else ""

    records: list[TaxRecord] = []
    hsn_map: dict[tuple[str, float], dict[str, Any]] = {}
    errors: list[str] = []

    for _, row in df.iterrows():
        pos = normalize_state_to_code(row.get("end_customer_state_new"))
        if pos is None:
            errors.append(f"Meesho: could not resolve state '{row.get('end_customer_state_new')}' — never skip the row.")
            continue
        txval = _to_float(row.get("total_taxable_sale_value"))
        if is_return:
            txval = -txval
        rate = money2(_to_float(row.get("gst_rate")))
        tax_amount = _to_float(row.get("tax_amount"))
        # Split by intra/inter against Meesho GSTIN (first 2 digits = state).
        intra = _is_intra(pos, gstin)
        iamt, camt, samt, csamt = split_tax(txval, rate, intra)
        iamt = money2(iamt + tax_amount) if intra else money2(iamt)  # keep platform tax split simple
        eco = str(row.get("eco_tcs_gstin") or "").strip() or "09AARCM9332R1CM"
        hsn = str(row.get("hsn_code") or "").strip() or None
        qty = _to_float(row.get("quantity"))
        if txval < 0:
            qty = -abs(qty)
        records.append(TaxRecord("meesho", pos, rate, txval, iamt, camt, samt,
                                 csamt, eco_gstin=eco, hsn=hsn, qty=qty,
                                 source_file=source))

        if hsn:
            key = (hsn, rate)
            if key not in hsn_map:
                hsn_map[key] = {"hsn": hsn, "uqc": "PCS", "qty": 0.0, "txval": 0.0,
                                "iamt": 0.0, "camt": 0.0, "samt": 0.0, "csamt": 0.0,
                                "rate": rate, "source_file": source}
            entry = hsn_map[key]
            entry["qty"] = money2(entry["qty"] + qty)
            entry["txval"] = money2(entry["txval"] + txval)
            entry["iamt"] = money2(entry["iamt"] + iamt)
            entry["camt"] = money2(entry["camt"] + camt)
            entry["samt"] = money2(entry["samt"] + samt)
            entry["csamt"] = money2(entry["csamt"] + csamt)
        else:
            errors.append("Meesho row has a value but no HSN — error.")

    return {"records": records, "hsn": list(hsn_map.values()), "messages": messages,
            "errors": errors, "gstin": gstin}
