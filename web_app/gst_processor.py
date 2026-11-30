"""gst_processor.py — CSV writer for the GST offline tool (B2CS CSV)."""

from __future__ import annotations

import csv
import io
from typing import Any

from gst_portal_rules import GST_STATE_CODES


def b2cs_csv(b2cs: list[dict[str, Any]]) -> str:
    """Write the B2CS CSV for the GST offline tool.

    Rows grouped by (POS, rate, ECO GSTIN). Headers:
    Type, Place Of Supply ("09-Uttar Pradesh"), Rate,
    Applicable % of Tax Rate (blank), Taxable Value, Cess Amount,
    E-Commerce GSTIN. Type = "E". CRLF line ends.
    """
    groups: dict[tuple[str, float, str], dict[str, float]] = {}
    for row in b2cs:
        pos = row["pos"]
        rate = row["rt"]
        eco = row.get("eco", "") or ""
        key = (pos, rate, eco)
        g = groups.setdefault(key, {"txval": 0.0, "csamt": 0.0})
        g["txval"] += row["txval"]
        g["csamt"] += row["csamt"]

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["Type", "Place Of Supply", "Rate",
                     "Applicable % of Tax Rate", "Taxable Value",
                     "Cess Amount", "E-Commerce GSTIN"])
    for (pos, rate, eco), g in sorted(groups.items()):
        pos_name = GST_STATE_CODES.get(pos, pos)
        writer.writerow(["E", f"{pos}-{pos_name}", rate, "", g["txval"],
                         g["csamt"], eco])
    return buf.getvalue()
