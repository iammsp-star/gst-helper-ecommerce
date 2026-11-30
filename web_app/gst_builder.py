"""gst_builder.py — pipeline: period resolution, de-dup, per-platform status,
consolidation, GSTR-1 payloads, validation and result cards."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from gst_autodetect import (DetectedFile, KIND_AMAZON_MTR, KIND_AMAZON_RTF,
                            KIND_FLIPKART_GSTR, KIND_FLIPKART_SALES,
                            KIND_MEESHO_INVOICES, KIND_MEESHO_RETURNS,
                            KIND_MEESHO_SALES, PLATFORM_AMAZON,
                            PLATFORM_FLIPKART, PLATFORM_MEESHO)
from gst_parsers import (TaxRecord, money2, split_tax, parse_amazon_mtr,
                         parse_amazon_rtf, parse_flipkart_gstr, parse_flipkart_sales,
                         parse_meesho_tcs, normalize_state_to_code, _is_intra)
from gst_ext_parsers import (DEFAULT_ECO_GSTIN, HSNRow, B2CLInvoice,
                             build_series, group_b2cl, reconcile_hsn)

PERIOD_RE = re.compile(r"^(0[1-9]|1[0-2])\d{4}$")

POLICY_BY_PLATFORM = {PLATFORM_AMAZON: "runs", PLATFORM_FLIPKART: "runs",
                      PLATFORM_MEESHO: "span"}


@dataclass
class PlatformStatus:
    platform: str
    status: str  # ok | partial | error | missing
    detail: str
    files: list[str] = field(default_factory=list)
    gstin: str = ""
    records: list[TaxRecord] = field(default_factory=list)
    b2cl: list[dict[str, Any]] = field(default_factory=list)
    hsn: list[dict[str, Any]] = field(default_factory=list)
    docs: list[dict[str, Any]] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class PipelineResult:
    period: str
    period_source: str  # "user" | "auto"
    seller_gstin: str | None
    gstin_consistent: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    infos: list[str] = field(default_factory=list)
    platforms: dict[str, PlatformStatus] = field(default_factory=dict)
    excluded: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    b2cs: list[dict[str, Any]] = field(default_factory=list)
    b2cl: dict[str, list[B2CLInvoice]] = field(default_factory=dict)
    hsn: list[HSNRow] = field(default_factory=list)
    series: list[dict[str, Any]] = field(default_factory=list)
    processed_any: bool = False


# --------------------------------------------------------------------------- #
# Period
# --------------------------------------------------------------------------- #
def resolve_period(files: list[DetectedFile], user_period: str | None
                   ) -> tuple[str, str, list[str]]:
    """Return (period, period_source, messages). Raises ValueError on bad input."""
    messages: list[str] = []
    hints = [f.period_hint for f in files if f.is_recognised and f.period_hint]
    hints = [h for h in hints if h and re.fullmatch(r"\d{6}", h)]

    if user_period:
        user_period = user_period.strip()
        if not PERIOD_RE.match(user_period):
            raise ValueError("Period must be MMYYYY (month 01-12), e.g. 062026.")
        return user_period, "user", messages

    if hints:
        period = Counter(hints).most_common(1)[0][0]
        messages.append(f"Return period auto-detected: {period[:2]}/{period[2:]}.")
        return period, "auto", messages

    raise ValueError("No period could be detected from the files — please type "
                     "the return period (MMYYYY).")


# --------------------------------------------------------------------------- #
# Exclusion / de-dup
# --------------------------------------------------------------------------- #
def filter_files(files: list[DetectedFile], period: str
                 ) -> tuple[list[DetectedFile], list[str], str]:
    """Return (kept, excluded_messages, duplicate_warning).

    Recognised files whose period hint differs from the filing period are
    excluded. Several files of the same kind: keep the one matching the
    period (last scanned if tie).
    """
    kept: list[DetectedFile] = []
    excluded_messages: list[str] = []
    by_kind: dict[str, list[DetectedFile]] = {}
    for f in files:
        if not f.is_recognised:
            continue
        if (f.period_hint and re.fullmatch(r"\d{6}", f.period_hint)
                and f.period_hint != period):
            excluded_messages.append(
                f"File is for {f.period_hint[:2]}/{f.period_hint[2:]} but you "
                f"are filing {period[:2]}/{period[2:]} — EXCLUDED to protect "
                f"your filing.")
            continue
        by_kind.setdefault(f.kind, []).append(f)

    duplicate_warning = ""
    any_duplicate = False
    for kind, group in by_kind.items():
        matching = [f for f in group
                    if not f.period_hint or not re.fullmatch(r"\d{6}", f.period_hint)
                    or f.period_hint == period]
        choice = matching[-1] if matching else group[-1]
        kept.append(choice)
        for f in group:
            if f is not choice:
                excluded_messages.append(
                    f"Duplicate {kind} file '{f.source}' excluded — keeping "
                    f"the copy for {period[:2]}/{period[2:]}.")
                any_duplicate = True
    if any_duplicate:
        duplicate_warning = ("Several files were excluded as duplicates or "
                             "wrong-period files — see the file list above.")
    return kept, excluded_messages, duplicate_warning


# --------------------------------------------------------------------------- #
# Platform processing
# --------------------------------------------------------------------------- #
def process_platforms(kept: list[DetectedFile], period: str
                      ) -> dict[str, PlatformStatus]:
    amazon_files = [f for f in kept if f.platform == PLATFORM_AMAZON]
    flipkart_files = [f for f in kept if f.platform == PLATFORM_FLIPKART]
    meesho_files = [f for f in kept if f.platform == PLATFORM_MEESHO]

    statuses: dict[str, PlatformStatus] = {}
    if amazon_files:
        statuses[PLATFORM_AMAZON] = _process_amazon(amazon_files, period)
    if flipkart_files:
        statuses[PLATFORM_FLIPKART] = _process_flipkart(flipkart_files, period)
    if meesho_files:
        statuses[PLATFORM_MEESHO] = _process_meesho(meesho_files, period)
    return statuses


def _process_amazon(files: list[DetectedFile], period: str) -> PlatformStatus:
    rtf = next((f for f in files if f.kind == KIND_AMAZON_RTF), None)
    mtr = next((f for f in files if f.kind == KIND_AMAZON_MTR), None)
    messages: list[str] = []
    errors: list[str] = []
    status = "ok"
    detail = ""

    records: list[TaxRecord] = []
    b2cl: list[dict[str, Any]] = []
    hsn: list[dict[str, Any]] = []
    docs: list[dict[str, Any]] = []
    seller_gstins: list[str] = []

    if rtf:
        parsed = parse_amazon_rtf(rtf.data or b"", rtf.source)
        if parsed["gstin"]:
            seller_gstins.append(parsed["gstin"])
        records.extend(parsed["b2cs"])
        b2cl.extend(parsed["b2cl"])
        hsn.extend(parsed["hsn"])
        messages.extend(parsed["messages"])
        if not parsed["b2cs"]:
            status = "partial"
            detail = "B2C Small values missing."
    else:
        status = "partial"
        messages.append("Amazon RTF missing — invoice numbers missing (Table 13).")

    if mtr:
        parsed = parse_amazon_mtr(mtr.data or b"", mtr.source,
                                  seller_gstins[0] if seller_gstins else "")
        if parsed["gstin"]:
            seller_gstins.append(parsed["gstin"])
        docs.extend(parsed["documents"])
        hsn.extend(parsed["hsn"])
        messages.extend(parsed["messages"])
        if not records and not b2cl:
            for d in parsed["documents"]:
                if d.get("cancelled"):
                    continue
                pos = (normalize_state_to_code(d.get("bill_from_state"))
                       if d.get("bill_from_state") else
                       (normalize_state_to_code(seller_gstins[0][:2])
                        if seller_gstins else None))
                if pos is None:
                    continue
                records.append(TaxRecord("amazon", pos, d["rate"], d["txval"],
                                         d["iamt"], d["camt"], d["samt"], d["csamt"],
                                         eco_gstin=DEFAULT_ECO_GSTIN["amazon"],
                                         invoice_number=d["invoice_number"],
                                         source_file=mtr.source))
            detail = detail or "MTR used as values fallback (RTF absent)."
    elif rtf:
        messages.append("Amazon MTR missing — invoice numbers missing (Table 13).")

    if rtf and mtr:
        g1 = [g for g in seller_gstins if g]
        if len(set(g1)) > 1:
            messages.append("Amazon RTF and MTR GSTINs differ.")
            status = "partial"

    if status == "ok" and not records and not b2cl:
        status = "error"
        errors.append("Amazon: no usable values or invoices found.")

    return PlatformStatus(PLATFORM_AMAZON, status, detail,
                          [f.source for f in files],
                          seller_gstins[0] if seller_gstins else "",
                          records, b2cl, hsn, docs, messages, errors)


def _process_flipkart(files: list[DetectedFile], period: str) -> PlatformStatus:
    gstr = next((f for f in files if f.kind == KIND_FLIPKART_GSTR), None)
    sales = next((f for f in files if f.kind == KIND_FLIPKART_SALES), None)
    messages: list[str] = []
    errors: list[str] = []
    status = "ok"
    detail = ""

    records: list[TaxRecord] = []
    b2cl: list[dict[str, Any]] = []
    hsn: list[dict[str, Any]] = []
    docs: list[dict[str, Any]] = []
    seller_gstins: list[str] = []

    if gstr:
        parsed = parse_flipkart_gstr(gstr.data or b"", gstr.source)
        if parsed["gstin"]:
            seller_gstins.append(parsed["gstin"])
        eco = parsed["operator_gstin"] or DEFAULT_ECO_GSTIN["flipkart"]
        for row in parsed["intra"] + parsed["inter"]:
            pos = row["pos"] or (seller_gstins[0][:2] if seller_gstins[0] else "")
            records.append(TaxRecord("flipkart", pos, row["rate"], row["txval"],
                                     row["iamt"], row["camt"], row["samt"], row["csamt"],
                                     eco_gstin=eco, source_file=gstr.source))
        b2cl.extend(parsed["b2cl"])
        hsn.extend(parsed["hsn"])
        for s in parsed["series"]:
            docs.append({"doc_id": f"{s['from']}..{s['to']}", "kind": "invoice",
                         "totnum": s["totnum"], "cancel": s["cancel"],
                         "source_file": gstr.source})
        messages.extend(parsed["messages"])
    else:
        status = "partial"
        messages.append("Flipkart GSTR return report missing.")

    if sales:
        parsed = parse_flipkart_sales(sales.data or b"", sales.source)
        if parsed["gstin"]:
            seller_gstins.append(parsed["gstin"])
        for note in parsed["notes"] + parsed["cashback"]:
            docs.append({"doc_id": note["invoice_number"], "kind": note["kind"],
                         "txval": note["txval"], "pos": note["pos"], "rate": note["rate"],
                         "source_file": sales.source})
        messages.extend(parsed["messages"])
    elif gstr:
        status = "partial"
        messages.append("Flipkart Sales Report missing — credit-note series missing.")

    vals = [g for g in seller_gstins if g]
    if len(set(vals)) > 1:
        messages.append("Flipkart GSTINs differ across files.")
        status = "partial"

    if status == "ok" and not records and not b2cl:
        status = "error"
        errors.append("Flipkart: no usable values found.")

    return PlatformStatus(PLATFORM_FLIPKART, status, detail,
                          [f.source for f in files],
                          seller_gstins[0] if seller_gstins else "",
                          records, b2cl, hsn, docs, messages, errors)


def _process_meesho(files: list[DetectedFile], period: str) -> PlatformStatus:
    sales = next((f for f in files if f.kind == KIND_MEESHO_SALES), None)
    returns = next((f for f in files if f.kind == KIND_MEESHO_RETURNS), None)
    invoices = next((f for f in files if f.kind == KIND_MEESHO_INVOICES), None)
    messages: list[str] = []
    errors: list[str] = []
    status = "ok"
    detail = ""

    records: list[TaxRecord] = []
    hsn: list[dict[str, Any]] = []
    seller_gstins: list[str] = []

    if sales:
        parsed = parse_meesho_tcs(sales.data or b"", sales.source, is_return=False)
        if parsed["gstin"]:
            seller_gstins.append(parsed["gstin"])
        records.extend(parsed["records"])
        hsn.extend(parsed["hsn"])
        messages.extend(parsed["messages"])
        if parsed["errors"]:
            errors.extend(parsed["errors"])
            status = "error"

    if returns:
        if not sales:
            status = "error"
            errors.append("Meesho returns file present without a sales file — "
                          "returns cannot be netted against nothing.")
        else:
            parsed = parse_meesho_tcs(returns.data or b"", returns.source,
                                      is_return=True)
            if parsed["gstin"]:
                seller_gstins.append(parsed["gstin"])
            records.extend(parsed["records"])
            hsn.extend(parsed["hsn"])
            messages.extend(parsed["messages"])
            if parsed["errors"]:
                errors.extend(parsed["errors"])
                status = "error"
    elif sales:
        messages.append("Meesho sales without returns — assuming zero returns.")

    if invoices and not sales:
        status = "partial"
        errors.append("Meesho invoices file only — values missing.")
    elif invoices:
        messages.append("Meesho supplier tax invoice file noted (Table 13 reference).")

    if status == "ok" and not records:
        status = "error"
        errors.append("Meesho: no usable records found.")

    return PlatformStatus(PLATFORM_MEESHO, status, detail,
                          [f.source for f in files],
                          seller_gstins[0] if seller_gstins else "",
                          records, [], hsn, [], messages, errors)


# --------------------------------------------------------------------------- #
# GSTIN consistency
# --------------------------------------------------------------------------- #
def check_gstin_consistency(statuses: dict[str, PlatformStatus]
                            ) -> tuple[str | None, bool, list[str]]:
    errors: list[str] = []
    gstins = [st.gstin for st in statuses.values() if st.gstin]
    consistent = len(set(gstins)) <= 1
    seller_gstin = gstins[0] if gstins else None
    if not consistent:
        errors.append("Seller GSTIN differs across platforms — must be identical "
                      "on every report before filing.")
    return seller_gstin, consistent, errors


# --------------------------------------------------------------------------- #
# Consolidation
# --------------------------------------------------------------------------- #
def consolidate(statuses: dict[str, PlatformStatus], period: str,
                period_source: str) -> PipelineResult:
    errors: list[str] = []
    warnings: list[str] = []
    infos: list[str] = []

    seller_gstin, consistent, gstn_errors = check_gstin_consistency(statuses)
    errors.extend(gstn_errors)

    all_records: list[TaxRecord] = []
    all_b2cl: list[dict[str, Any]] = []
    all_hsn: list[dict[str, Any]] = []
    all_docs: list[dict[str, Any]] = []
    processed_any = False

    for platform, st in statuses.items():
        if st.status == "error":
            errors.extend([f"{platform}: {e}" for e in st.errors])
            continue
        if st.status == "missing":
            warnings.append(f"{platform}: no report found for this platform.")
            continue
        processed_any = True
        all_records.extend(st.records)
        all_b2cl.extend(st.b2cl)
        all_hsn.extend(st.hsn)
        all_docs.extend(st.docs)
        if st.messages:
            if st.status == "partial":
                warnings.extend([f"{platform}: {m}" for m in st.messages])
            else:
                infos.extend([f"{platform}: {m}" for m in st.messages])

    if not processed_any:
        errors.append("No platform could be processed — upload Amazon, Flipkart or "
                      "Meesho reports for this period.")

    b2cs = _build_b2cs(all_records, seller_gstin or "")
    b2cl_grouped = group_b2cl(all_b2cl)
    hsn_rows, hsn_warnings = reconcile_hsn(all_hsn)
    warnings.extend(hsn_warnings)

    series_rows: list[dict[str, Any]] = []
    for platform, st in statuses.items():
        policy = POLICY_BY_PLATFORM.get(platform, "runs")
        series_rows.extend(_series_to_dicts(build_series(st.docs, policy), platform))

    return PipelineResult(period=period, period_source=period_source,
                          seller_gstin=seller_gstin, gstin_consistent=consistent,
                          errors=errors, warnings=warnings, infos=infos,
                          platforms=statuses, b2cs=b2cs, b2cl=b2cl_grouped,
                          hsn=hsn_rows, series=series_rows,
                          processed_any=processed_any)


def _build_b2cs(records: list[TaxRecord], seller_gstin: str
                ) -> list[dict[str, Any]]:
    groups: dict[tuple[str, float, str], dict[str, float]] = {}
    for r in records:
        intra = _is_intra(r.pos_code, seller_gstin)
        key = (r.pos_code, money2(r.rate_percent), "INTRA" if intra else "INTER",
               r.eco_gstin or "")
        g = groups.setdefault(key, {"txval": 0.0, "iamt": 0.0, "camt": 0.0,
                                    "samt": 0.0, "csamt": 0.0,
                                    "eco": r.eco_gstin or ""})
        g["txval"] = money2(g["txval"] + r.txval)
        g["iamt"] = money2(g["iamt"] + r.iamt)
        g["camt"] = money2(g["camt"] + r.camt)
        g["samt"] = money2(g["samt"] + r.samt)
        g["csamt"] = money2(g["csamt"] + r.csamt)

    out: list[dict[str, Any]] = []
    for (pos, rate, sply, _eco), g in groups.items():
        if money2(g["txval"]) == 0:
            continue
        iamt, camt, samt, csamt = split_tax(g["txval"], rate, sply == "INTRA")
        out.append({"sply_ty": sply, "pos": pos, "typ": "OE", "txval": g["txval"],
                    "rt": rate, "iamt": iamt, "camt": camt, "samt": samt,
                    "csamt": csamt, "eco": g["eco"]})
    out.sort(key=lambda r: (r["sply_ty"], r["pos"], r["rt"]))
    return out


def _series_to_dicts(rows, platform: str) -> list[dict[str, Any]]:
    return [{"doc_num": r.doc_num, "from": r.from_, "to": r.to,
             "totnum": int(r.totnum), "cancel": int(r.cancel),
             "net_issue": int(r.net_issue), "platform": platform} for r in rows]


# --------------------------------------------------------------------------- #
# GSTR-1 payload
# --------------------------------------------------------------------------- #
def build_gstr1_payload(result: PipelineResult, gstin: str) -> dict[str, Any]:
    """Build the GSTR-1 combined JSON root."""
    sections: dict[str, Any] = {}
    if result.b2cs:
        sections["b2cs"] = [dict(r) for r in result.b2cs]
    if result.b2cl:
        sections["b2cl"] = [_b2cl_section(pos, invs) for pos, invs
                            in sorted(result.b2cl.items())]
    if result.hsn:
        sections["hsn"] = {"hsn_b2c": [_hsn_entry(i + 1, h)
                                       for i, h in enumerate(result.hsn)]}
    if result.series:
        sections["doc_issue"] = {"doc_det": _doc_det(result.series)}
    root: dict[str, Any] = {
        "gstin": gstin,
        "fp": result.period,
        "version": "GST3.2.4",
        "hash": gstr1_hash(gstin, result.period, sections),
    }
    root.update(sections)
    return root


def _b2cl_section(pos: str, invs: list[B2CLInvoice]) -> dict[str, Any]:
    items = []
    for inv in invs:
        # B2CL from marketplace reports is IGST (inter-state, high value).
        iamt, camt, samt, csamt = split_tax(inv.txval, inv.rate, False)
        items.append({"num": len(items) + 1, "itm_det": {
            "rt": inv.rate, "txval": inv.txval, "iamt": iamt, "camt": camt,
            "samt": samt, "csamt": inv.csamt,
        }, "invoice": {"inum": inv.inum, "idt": inv.idt, "val": inv.val}})
    return {"pos": pos, "inv": items}


def _hsn_entry(num: int, h: HSNRow) -> dict[str, Any]:
    return {"num": num, "hsn_sc": h.hsn, "uqc": h.uqc, "qty": h.qty, "txval": h.txval,
            "iamt": h.iamt, "camt": h.camt, "samt": h.samt, "csamt": h.csamt,
            "rt": h.rate, "desc": ""}


def _doc_det(series: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_num: dict[int, list[dict[str, Any]]] = {}
    for s in series:
        by_num.setdefault(s["doc_num"], []).append(s)
    out = []
    for doc_num in sorted(by_num):
        docs = []
        for i, s in enumerate(by_num[doc_num], 1):
            docs.append({"num": i, "from": s["from"], "to": s["to"],
                         "totnum": s["totnum"], "cancel": s["cancel"],
                         "net_issue": s["net_issue"]})
        out.append({"doc_num": doc_num, "docs": docs})
    return out


def gstr1_hash(gstin: str, fp: str, sections: dict[str, Any]) -> str:
    h = hashlib.sha256()
    h.update(f"{gstin}|{fp}".encode("utf-8"))
    for section in ("b2cs", "b2cl", "hsn", "doc_issue"):
        h.update(str(sections.get(section)).encode("utf-8"))
    return h.hexdigest()[:24]
