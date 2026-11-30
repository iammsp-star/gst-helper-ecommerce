"""gst3b_builder.py — GSTR-2B parser + GSTR-3B builder + checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from gst_parsers import money2

ZERO = {"txval": 0, "iamt": 0, "camt": 0, "samt": 0, "csamt": 0}


@dataclass
class GSTR2BData:
    period: str
    gstin: str
    itc_sum: dict[str, float]  # igst, cgst, sgst, cess available
    docs: list[dict[str, Any]]  # eligible / ineligible docs
    eligible: dict[str, float]
    ineligible: dict[str, float]
    raw: dict[str, Any]


def parse_gstr2b(data: bytes) -> GSTR2BData:
    """Parse a GST-portal GSTR-2B JSON.

    Root (or root["data"]) holds a dict "docdata", or "rtnprd" with
    itcsumm/docdata.
    """
    import json
    root = json.loads(data.decode("utf-8-sig"))
    block = root.get("data") if isinstance(root.get("data"), dict) else root
    if not isinstance(block, dict):
        block = root

    rtnprd = str(block.get("rtnprd") or root.get("rtnprd") or "")
    gstin = str(block.get("gstin") or root.get("gstin") or "")

    itc_sum = {"igst": 0.0, "cgst": 0.0, "sgst": 0.0, "cess": 0.0}
    itcsumm = block.get("itcsumm") or {}
    if isinstance(itcsumm, dict):
        for key, target in (("igst", "igst"), ("cgst", "cgst"),
                            ("sgst", "sgst"), ("cess", "cess")):
            try:
                itc_sum[target] = float(itcsumm.get(key, 0) or 0)
            except (TypeError, ValueError):
                itc_sum[target] = 0.0

    docdata = block.get("docdata") or []
    if not isinstance(docdata, list):
        docdata = []

    docs: list[dict[str, Any]] = []
    eligible = {"igst": 0.0, "cgst": 0.0, "sgst": 0.0, "cess": 0.0}
    ineligible = {"igst": 0.0, "cgst": 0.0, "sgst": 0.0, "cess": 0.0}
    for d in docdata:
        if not isinstance(d, dict):
            continue
        elig = str(d.get("itc_eligibility") or d.get("eligibility") or "").upper()
        try:
            vals = {"igst": float(d.get("igst") or 0),
                    "cgst": float(d.get("cgst") or 0),
                    "sgst": float(d.get("sgst") or 0),
                    "cess": float(d.get("cess") or 0)}
        except (TypeError, ValueError):
            vals = {"igst": 0.0, "cgst": 0.0, "sgst": 0.0, "cess": 0.0}
        target = eligible if elig in ("ELIGIBLE", "ELG") else ineligible
        for k in vals:
            target[k] = money2(target[k] + vals[k])
        docs.append({"doc_type": d.get("doc_type"), "doc_num": d.get("doc_num"),
                     "gstin": d.get("gstin"), "eligibility": elig, **vals})

    return GSTR2BData(period=rtnprd, gstin=gstin, itc_sum=itc_sum,
                      docs=docs, eligible=eligible, ineligible=ineligible,
                      raw=root)


def build_gstr3b(gstin: str, period: str, b2cs: list[dict[str, Any]],
                 b2cl: dict[str, list], gstr2b: GSTR2BData | None) -> dict[str, Any]:
    """Build the GSTR-3B offline-utility JSON root."""
    # Outward supplies: B2CL (Table 5) + B2CS.
    osup_txval = 0.0
    osup_iamt = osup_camt = osup_samt = osup_csamt = 0.0
    for sec in b2cl.values():
        for inv in sec:
            rate = inv["rate"] if isinstance(inv, dict) else inv.rate
            txval = inv["txval"] if isinstance(inv, dict) else inv.txval
            iamt = inv["iamt"] if isinstance(inv, dict) else inv.iamt
            camt = inv["camt"] if isinstance(inv, dict) else inv.camt
            samt = inv["samt"] if isinstance(inv, dict) else inv.samt
            csamt = inv["csamt"] if isinstance(inv, dict) else inv.csamt
            det = {"rt": rate, "txval": txval, "iamt": iamt, "camt": camt,
                   "samt": samt, "csamt": csamt}
            osup_txval += det["txval"]
            osup_iamt += det["iamt"]
            osup_camt += det["camt"]
            osup_samt += det["samt"]
            osup_csamt += det["csamt"]

    # B2CS split intra/inter.
    inter_details: list[dict[str, Any]] = []
    inter_txval = 0.0
    inter_iamt = 0.0
    intra_txval = 0.0
    for row in b2cs:
        if row["sply_ty"] == "INTER":
            inter_details.append({"pos": row["pos"], "txval": row["txval"],
                                  "iamt": row["iamt"]})
            inter_txval += row["txval"]
            inter_iamt += row["iamt"]
        else:
            intra_txval += row["txval"]

    osup_txval = money2(osup_txval + intra_txval)
    osup_iamt = money2(osup_iamt)
    osup_camt = money2(osup_camt)
    osup_samt = money2(osup_samt)
    osup_csamt = money2(osup_csamt)

    # ITC from GSTR-2B.
    if gstr2b:
        itc_avl = {"ty": "ISRC", "iamt": gstr2b.itc_sum["cgst"],
                   "camt": gstr2b.itc_sum["cgst"], "samt": gstr2b.itc_sum["sgst"],
                   "csamt": gstr2b.itc_sum["cess"]}
        # IGST available goes under IMPG/IMPS-style handling; put IGST in OTH.
        itc_oth = {"ty": "OTH", "iamt": gstr2b.itc_sum["igst"],
                   "camt": 0, "samt": 0, "csamt": 0}
        itc_inelg_oth = {"ty": "OTH", **gstr2b.ineligible}
    else:
        itc_avl = {"ty": "ISRC", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0}
        itc_oth = {"ty": "OTH", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0}
        itc_inelg_oth = {"ty": "OTH", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0}

    itc_net_iamt = money2(itc_avl["iamt"] + itc_oth["iamt"])
    itc_net_camt = money2(itc_avl["camt"] + itc_oth["camt"])
    itc_net_samt = money2(itc_avl["samt"] + itc_oth["samt"])
    itc_net_csamt = money2(itc_avl["csamt"] + itc_oth["csamt"])

    root: dict[str, Any] = {
        "gstin": gstin,
        "ret_period": period,
        "sup_details": {
            "osup_det": {"txval": osup_txval, "iamt": osup_iamt, "camt": osup_camt,
                         "samt": osup_samt, "csamt": osup_csamt},
            "osup_zero": {"txval": 0, "iamt": 0, "csamt": 0},
            "osup_nil_exmp": {"txval": 0},
            "isup_rev": {"txval": 0, "iamt": 0, "camt": 0, "samt": 0, "csamt": 0},
            "osup_nongst": {"txval": 0},
        },
        "inter_sup": {"unreg_details": inter_details},
        "itc_elg": {
            "itc_avl": [
                {"ty": "IMPG", "iamt": 0, "csamt": 0},
                {"ty": "IMPS", "iamt": 0, "csamt": 0},
                itc_avl,
                {"ty": "ISD", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0},
                itc_oth,
            ],
            "itc_rev": [
                {"ty": "RUL", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0},
                {"ty": "OTH", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0},
            ],
            "itc_net": {"iamt": itc_net_iamt, "camt": itc_net_camt,
                        "samt": itc_net_samt, "csamt": itc_net_csamt},
            "itc_inelg": [
                {"ty": "RUL", "iamt": 0, "camt": 0, "samt": 0, "csamt": 0},
                itc_inelg_oth,
            ],
        },
        "inward_sup": {"isup_det": {"txval": 0, "iamt": 0, "camt": 0, "samt": 0,
                                    "csamt": 0}},
    }
    return _json_numbers(root)


def _json_numbers(node: Any) -> Any:
    """Convert floats to int when whole, max 2 decimals otherwise."""
    from gst_parsers import json_number
    if isinstance(node, dict):
        return {k: _json_numbers(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_json_numbers(v) for v in node]
    if isinstance(node, float):
        return json_number(node)
    return node


def gstr3b_checks(root: dict[str, Any], gstr2b: GSTR2BData | None) -> list[str]:
    """Pre-upload sanity checks; returns visible messages."""
    msgs: list[str] = []
    sd = root["sup_details"]
    osup = sd["osup_det"]
    itc = root["itc_elg"]["itc_net"]
    inter_tax = money2(sum(d.get("iamt", 0) for d in root["inter_sup"]["unreg_details"]))
    output_tax = money2(osup["iamt"] + osup["camt"] + osup["samt"] + osup["csamt"] + inter_tax)
    itc_total = money2(itc["iamt"] + itc["camt"] + itc["samt"] + itc["csamt"])
    payable = money2(output_tax - itc_total)

    if output_tax == 0 and itc_total == 0:
        msgs.append("No output tax and no ITC — nil return.")
    if payable < 0:
        msgs.append(f"ITC ({itc_total}) exceeds output tax ({output_tax}) — "
                    "excess ITC carried forward; nothing payable this period.")
    elif payable > 0:
        msgs.append(f"Estimated tax payable: {payable} (output {output_tax} minus ITC {itc_total}).")

    if gstr2b and gstr2b.ineligible and any(gstr2b.ineligible[k] != 0 for k in gstr2b.ineligible):
        msgs.append("GSTR-2B contains ineligible ITC — reviewed under itc_inelg.")

    if not root["inter_sup"]["unreg_details"]:
        msgs.append("No inter-state B2CS supplies — Table 3.1(c) will be nil.")
    return msgs
