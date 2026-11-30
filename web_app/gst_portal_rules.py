"""gst_portal_rules.py — GST portal master data and pre-upload rule checks.

Standalone: no imports from other project modules.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------- #
# GST state code master (code -> name)
# --------------------------------------------------------------------------- #
GST_STATE_CODES = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab",
    "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana", "07": "Delhi",
    "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam",
    "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh",
    "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu",
    "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep",
    "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
    "99": "Center Jurisdiction",
}

# Retired codes -> current code (portal rejects them: RET191240).
RETIRED_CODES = {"25": "26", "28": "37"}

VALID_GST_RATES = (0.0, 0.25, 0.5, 1.5, 3.0, 5.0, 6.0, 12.0, 18.0, 28.0)

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PERIOD_RE = re.compile(r"^(0[1-9]|1[0-2])\d{4}$")


def validate_gstin(gstin: str) -> list[str]:
    messages: list[str] = []
    if not gstin:
        messages.append("Seller GSTIN is missing.")
        return messages
    if len(gstin) != 15:
        messages.append(f"GSTIN must be 15 characters (got {len(gstin)}).")
    if not GSTIN_RE.match(gstin):
        messages.append("GSTIN format is invalid.")
    code = gstin[:2]
    if code in RETIRED_CODES:
        messages.append(f"GSTIN state code {code} is retired — use {RETIRED_CODES[code]} "
                        "(portal error RET191240).")
    elif code not in GST_STATE_CODES:
        messages.append(f"GSTIN state code {code} is not a valid GST state code.")
    return messages


def validate_period(period: str) -> list[str]:
    messages: list[str] = []
    if not PERIOD_RE.match(period or ""):
        messages.append("Return period must be MMYYYY (month 01-12).")
    return messages


def state_name(code: str) -> str:
    return GST_STATE_CODES.get(code, code)


def check_gstr1_payload(payload: dict) -> list[str]:
    """Basic structural pre-upload checks for a GSTR-1 JSON root."""
    messages: list[str] = []
    gstin = payload.get("gstin", "")
    messages.extend(validate_gstin(gstin))
    messages.extend(validate_period(payload.get("fp", "")))
    if payload.get("version") != "GST3.2.4":
        messages.append("GSTR-1 version should be GST3.2.4.")
    if not payload.get("hash"):
        messages.append("GSTR-1 hash is missing.")

    if "b2cs" in payload:
        for i, row in enumerate(payload["b2cs"]):
            for key in ("sply_ty", "pos", "typ", "txval", "rt", "iamt",
                        "camt", "samt", "csamt"):
                if key not in row:
                    messages.append(f"b2cs[{i}] missing key {key}.")
            if row.get("pos") and row["pos"] not in GST_STATE_CODES:
                messages.append(f"b2cs[{i}] has unknown POS code {row['pos']}.")
            rate = row.get("rt")
            if rate is not None and float(rate) not in VALID_GST_RATES:
                messages.append(f"b2cs[{i}] rate {rate} is not a standard GST rate.")

    if "b2cl" in payload:
        for i, sec in enumerate(payload["b2cl"]):
            if sec.get("pos") and sec["pos"] not in GST_STATE_CODES:
                messages.append(f"b2cl[{i}] has unknown POS code {sec['pos']}.")
            for j, inv in enumerate(sec.get("inv", [])):
                if not inv.get("inum"):
                    messages.append(f"b2cl[{i}].inv[{j}] missing invoice number.")
                if not inv.get("idt"):
                    messages.append(f"b2cl[{i}].inv[{j}] missing invoice date.")
                for k, itm in enumerate(inv.get("itms", [])):
                    det = itm.get("itm_det", {})
                    rate = det.get("rt")
                    if rate is not None and float(rate) not in VALID_GST_RATES:
                        messages.append(f"b2cl[{i}].inv[{j}].itms[{k}] rate {rate} "
                                        "is not a standard GST rate.")

    if "doc_issue" in payload:
        for det in payload["doc_issue"].get("doc_det", []):
            for d in det.get("docs", []):
                if d.get("net_issue", 0) < 0:
                    messages.append(f"doc_issue doc_num {det.get('doc_num')} has "
                                    "negative net_issue.")
    return messages
