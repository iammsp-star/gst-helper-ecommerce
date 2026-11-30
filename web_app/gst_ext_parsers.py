"""gst_ext_parsers.py — HSN reconciliation, document-series (Table 13) builders
and B2CL grouping shared across platforms."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import re

from gst_parsers import money2

# --------------------------------------------------------------------------- #
# Default E-Commerce operator GSTINs (overridden by report values when present)
# --------------------------------------------------------------------------- #
DEFAULT_ECO_GSTIN = {
    "amazon": "27AAPCA8805L1ZS",
    "flipkart": "29AAACF1435D1Z5",
    "meesho": "09AARCM9332R1CM",
}

# Valid GST rates for snapping derived rates.
_VALID_RATES = (0.0, 0.25, 0.5, 1.5, 3.0, 5.0, 6.0, 12.0, 18.0, 28.0)


# --------------------------------------------------------------------------- #
# HSN tax reconciliation (section 5.7)
# --------------------------------------------------------------------------- #
@dataclass
class HSNRow:
    hsn: str
    uqc: str
    qty: float
    txval: float
    iamt: float
    camt: float
    samt: float
    csamt: float
    rate: float
    source_file: str = ""
    derived_rate: bool = False


def reconcile_hsn(rows: list[dict[str, Any]]) -> tuple[list[HSNRow], list[str]]:
    """Ensure tax == taxable x rate for every HSN row.

    Platform sheets sometimes report GROSS tax on NET taxable value
    (e.g. 100% promo free shipments). When |expected - got| > 0.02, trust
    taxable value and recompute the tax, keeping the split. Rate 0 or tax 0
    -> warn only, no correction. Every correction is a visible warning.
    """
    out: list[HSNRow] = []
    warnings: list[str] = []
    for row in rows:
        hsn = row.get("hsn") or "UNKNOWN"
        txval = money2(row.get("txval", 0.0))
        rate = money2(row.get("rate", 0.0))
        iamt = money2(row.get("iamt", 0.0))
        camt = money2(row.get("camt", 0.0))
        samt = money2(row.get("samt", 0.0))
        csamt = money2(row.get("csamt", 0.0))
        got = money2(iamt + camt + samt + csamt)
        expected = money2(txval * rate / 100.0)

        if rate == 0 or got == 0:
            if rate == 0 and txval != 0:
                warnings.append(f"HSN {hsn}: rate is 0% — no tax correction.")
            elif got == 0 and expected != 0:
                warnings.append(f"HSN {hsn}: tax reported as 0 but taxable value is "
                                f"{txval} at {rate}% — warned, not corrected.")
            out.append(HSNRow(hsn, row.get("uqc", "PCS"), money2(row.get("qty", 0.0)),
                              txval, iamt, camt, samt, csamt, rate,
                              row.get("source_file", ""), row.get("derived_rate", False)))
            continue

        diff = abs(expected - got)
        if diff <= 0.02:
            out.append(HSNRow(hsn, row.get("uqc", "PCS"), money2(row.get("qty", 0.0)),
                              txval, iamt, camt, samt, csamt, rate,
                              row.get("source_file", ""), row.get("derived_rate", False)))
            continue

        # Recompute, trusting taxable value.
        iamt2, camt2, samt2, csamt2 = _recompute_split(txval, rate, iamt, camt, samt, csamt)
        warnings.append(
            f"HSN {hsn}: tax reconciled {got} -> {money2(iamt2 + camt2 + samt2 + csamt2)} "
            f"(taxable {txval} x rate {rate}%)."
        )
        out.append(HSNRow(hsn, row.get("uqc", "PCS"), money2(row.get("qty", 0.0)),
                          txval, iamt2, camt2, samt2, csamt2, rate,
                          row.get("source_file", ""), row.get("derived_rate", False)))
    return out, warnings


def _recompute_split(txval: float, rate: float, iamt: float, camt: float,
                     samt: float, csamt: float) -> tuple[float, float, float, float]:
    total = money2(txval * rate / 100.0)
    pure_igst = iamt != 0 and camt == 0 and samt == 0
    pure_intra = iamt == 0 and camt != 0 and samt != 0
    if pure_igst:
        return money2(total), 0.0, 0.0, 0.0
    if pure_intra:
        cgst = total / 2.0
        return 0.0, money2(cgst), money2(total - cgst), 0.0
    # Mixed row: scale each head, put residue on the largest head.
    heads = [("iamt", iamt), ("camt", camt), ("samt", samt), ("csamt", csamt)]
    non_zero = [(k, v) for k, v in heads if v != 0]
    largest = max(non_zero, key=lambda kv: kv[1])[0]
    scale = total / money2(sum(v for _, v in non_zero))
    new = {k: money2(v * scale) for k, v in non_zero}
    new[largest] = money2(total - sum(v for k, v in new.items() if k != largest))
    return new.get("iamt", 0.0), new.get("camt", 0.0), new.get("samt", 0.0), new.get("csamt", 0.0)


# --------------------------------------------------------------------------- #
# Document series (Table 13)
# --------------------------------------------------------------------------- #
@dataclass
class DocRef:
    kind: str  # invoice | debit | credit
    doc_id: str
    prefix: str
    digits: int
    number: int
    cancelled: bool = False


def _split_doc_id(doc_id: str) -> tuple[str, int, int] | None:
    """Split an invoice id into (prefix, trailing number, digit width)."""
    if not doc_id:
        return None
    m = re.search(r"(\d+)$", doc_id)
    if not m:
        return None
    prefix = doc_id[:m.start()]
    digits = len(m.group(1))
    return prefix, int(m.group(1)), digits


@dataclass
class SeriesRow:
    doc_num: int  # 1 invoice, 4 debit note, 5 credit note
    from_: str
    to: str
    totnum: int
    cancel: int
    net_issue: int


_KIND_DOC_NUM = {"invoice": 1, "debit": 4, "credit": 5}


def build_series(docs: list[dict[str, Any]], policy: str) -> list[SeriesRow]:
    """Build Table 13 document-issue rows.

    policy "runs" (Amazon, Flipkart): each contiguous run = own row; cancelled
    marks the run cancelled. policy "span" (Meesho): one row min..max with
    totnum = span and cancel = gaps + explicit cancels.
    """
    by_group: dict[tuple[str, str, int], list[DocRef]] = {}
    singles: list[DocRef] = []

    for doc in docs:
        doc_id = str(doc.get("doc_id") or doc.get("invoice_number") or "")
        kind = doc.get("kind", "invoice")
        cancelled = bool(doc.get("cancelled"))
        split = _split_doc_id(doc_id)
        if split is None:
            singles.append(DocRef(kind, doc_id, doc_id, 0, 0, cancelled))
            continue
        prefix, number, digits = split
        by_group.setdefault((kind, prefix, digits), []).append(
            DocRef(kind, doc_id, prefix, digits, number, cancelled))

    rows: list[SeriesRow] = []

    for (kind, prefix, _digits), refs in by_group.items():
        refs.sort(key=lambda r: r.number)
        if policy == "span":
            rows.extend(_span_series(kind, prefix, refs))
        else:
            rows.extend(_run_series(kind, prefix, refs))

    for ref in singles:
        rows.append(SeriesRow(_KIND_DOC_NUM.get(ref.kind, 1), ref.doc_id, ref.doc_id,
                              1, 1 if ref.cancelled else 0, 0 if ref.cancelled else 1))

    rows.sort(key=lambda r: (r.doc_num, r.from_, r.to))
    return rows


def _run_series(kind: str, prefix: str, refs: list[DocRef]) -> list[SeriesRow]:
    rows: list[SeriesRow] = []
    run: list[DocRef] = []
    for ref in refs + [DocRef(kind, "", "", 0, 0, False)]:  # sentinel
        if run and (ref.number != run[-1].number + 1 or ref.cancelled != run[-1].cancelled):
            rows.append(_emit_run(kind, prefix, run))
            run = []
        run.append(ref)
    return rows


def _emit_run(kind: str, prefix: str, run: list[DocRef]) -> SeriesRow:
    cancelled = any(r.cancelled for r in run)
    from_ = f"{prefix}{run[0].number:0{run[0].digits}d}"
    to = f"{prefix}{run[-1].number:0{run[-1].digits}d}"
    totnum = run[-1].number - run[0].number + 1
    cancel = totnum if cancelled else 0
    return SeriesRow(_KIND_DOC_NUM[kind], from_, to, totnum, cancel, totnum - cancel)


def _span_series(kind: str, prefix: str, refs: list[DocRef]) -> list[SeriesRow]:
    nums = [r.number for r in refs]
    cancels = sum(1 for r in refs if r.cancelled)
    lo, hi = min(nums), max(nums)
    span = hi - lo + 1
    gaps = span - len(nums)
    cancel = cancels + gaps
    from_ = f"{prefix}{lo:0{refs[0].digits}d}"
    to = f"{prefix}{hi:0{refs[0].digits}d}"
    return [SeriesRow(_KIND_DOC_NUM[kind], from_, to, span, cancel, span - cancel)]


# --------------------------------------------------------------------------- #
# B2CL grouping
# --------------------------------------------------------------------------- #
@dataclass
class B2CLInvoice:
    pos: str
    inum: str
    idt: str
    val: float
    rate: float
    txval: float
    iamt: float
    camt: float
    samt: float
    csamt: float
    etin: str
    items: list[dict[str, Any]] = field(default_factory=list)
    source_file: str = ""


def group_b2cl(rows: list[dict[str, Any]]) -> dict[str, list[B2CLInvoice]]:
    """Group B2CL invoice dicts by POS code."""
    grouped: dict[str, list[B2CLInvoice]] = {}
    for row in rows:
        inv = B2CLInvoice(
            pos=row["pos"], inum=row["invoice_number"], idt=row["invoice_date"],
            val=row["val"], rate=row["rate"], txval=row["txval"],
            iamt=row["iamt"], camt=row["camt"], samt=row["samt"],
            csamt=row["csamt"], etin=row.get("etin", ""),
            source_file=row.get("source_file", ""))
        grouped.setdefault(row["pos"], []).append(inv)
    return grouped
