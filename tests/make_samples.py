"""Generate synthetic sample files for demo / manual testing (no real data)."""

from __future__ import annotations

import io
import json
import os
import zipfile

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, os.pardir, "samples")
SELLER = "27AAAAA0000A1Z5"
AMZ_ECO = "27AAPCA8805L1ZS"
FK_ECO = "29AAACF1435D1Z5"
MH_ECO = "09AARCM9332R1CM"


def write_xlsx(path, sheets):
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, rows in sheets.items():
            pd.DataFrame(rows[1:], columns=rows[0]).to_excel(xw, sheet_name=name, index=False)


def write_csv(path, header, rows):
    pd.DataFrame(rows, columns=header).to_csv(path, index=False)


def main():
    os.makedirs(SAMPLES, exist_ok=True)

    # Amazon Ready-to-File
    write_xlsx(os.path.join(SAMPLES, "amazon_rtf_sample.xlsx"), {
        "GSTIN": [["Label"], ["Merchant GSTIN"], [SELLER]],
        "B2C Small": [["Place Of Supply", "Taxable Value", "Rate", "Cess Amount", "E-Commerce GSTIN"],
                      ["09-Uttar Pradesh", "10000", "0.05", "0", AMZ_ECO],
                      ["19-West Bengal", "5000", "0.12", "0", AMZ_ECO]],
        "B2C Large": [["Place Of Supply", "Invoice Number", "Invoice date", "Invoice Value",
                       "Rate", "Taxable Value", "Cess Amount", "E-Commerce GSTIN"],
                      ["07-Delhi", "INV-BL-1", "15-06-2026", "118000", "0.18", "100000", "0",
                       AMZ_ECO]],
        "HSN Summary": [["HSN", "Description", "UQC", "Total Quantity", "Taxable Value",
                         "Integrated Tax Amount", "Central Tax Amount", "State/UT Tax Amount",
                         "Cess Amount", "Rate"],
                        ["6109", "T-shirts", "PCS", "10", "15000", "900", "450", "450", "0", "0.05"]],
    })

    # Amazon MTR
    write_csv(os.path.join(SAMPLES, "amazon_mtr_sample.csv"),
              ["Transaction Type", "Invoice Number", "Invoice Date", "Order Date",
               "Seller Gstin", "Ship To State", "Bill From State",
               "Tax Exclusive Gross", "Igst Rate", "Cgst Rate", "Sgst Rate",
               "Igst Tax", "Cgst Tax", "Sgst Tax", "Compensatory Cess Tax",
               "Hsn/sac", "Quantity"],
              [["Shipment", "INV-MTR-1", "10-06-2026", "09-06-2026", SELLER,
                "09-Uttar Pradesh", "09-Uttar Pradesh", "1000", "0.18", "0", "0",
                "180", "0", "0", "0", "6109", "2"]])

    # Flipkart GSTR return report
    write_xlsx(os.path.join(SAMPLES, "flipkart_gstr_sample.xlsx"), {
        "Section 3 in GSTR-8": [["GSTIN of Flipkart.Com"], [FK_ECO]],
        "Section 7(A)(2) in GSTR-1": [["GSTIN", "Place Of Supply", "Aggregate Taxable Value Rs.",
                                       "CGST %", "SGST/UT %", "CGST Amount Rs.",
                                       "SGST /UT Amount Rs.", "CESS Amount Rs."],
                                      [SELLER, "09-Uttar Pradesh", "2000", "9", "9",
                                       "180", "180", "0"]],
        "Section 7(B)(2) in GSTR-1": [["GSTIN", "Delivered State Code", "Delivered State (PoS)",
                                       "IGST %", "IGST Amount Rs.", "CESS Amount Rs.",
                                       "Aggregate Taxable Value Rs."],
                                      [SELLER, "IN-UP 09", "Uttar Pradesh", "18", "360", "0",
                                       "2000"]],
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

    # Flipkart Sales Report
    write_xlsx(os.path.join(SAMPLES, "flipkart_sales_sample.xlsx"), {
        "Sales Report": [["Event Type", "Buyer Invoice ID", "Buyer Invoice Date", "Order ID",
                          "Seller GSTIN", "Customer's Delivery State",
                          "Taxable Value (Final Invoice Amount -Taxes)", "IGST Rate",
                          "CGST Rate", "SGST Rate", "IGST Amount", "CGST Amount",
                          "SGST Amount", "HSN Code", "Item Quantity",
                          "Final Invoice Amount (Price after discount+Shipping Charges)"],
                         ["Sale", "FK-SALE-1", "10-06-2026", "OID-1", SELLER,
                          "Uttar Pradesh", "1000", "18", "9", "9", "180", "90", "90",
                          "6109", "2", "1180"]],
        "Cash Back Report": [["Document Type", "Customer's Delivery State", "Taxable Value",
                              "IGST Rate", "CGST Rate", "SGST Rate", "IGST Amount",
                              "CGST Amount", "SGST Amount", "Order ID",
                              "Credit Note ID/ Debit Note ID"],
                             ["Credit Note", "Uttar Pradesh", "300", "18", "9", "9",
                              "54", "27", "27", "OID-3", "CN-100"]],
    })

    # Meesho zip
    zpath = os.path.join(SAMPLES, "meesho_gst_sample.zip")
    sales_df = pd.DataFrame([{
        "gstin": SELLER, "sub_order_num": "S1", "end_customer_state_new": "Uttar Pradesh",
        "total_taxable_sale_value": "1000", "tax_amount": "180", "gst_rate": "18",
        "hsn_code": "6109", "quantity": "2", "eco_tcs_gstin": MH_ECO,
        "financial_year": "2026-2027", "month_number": "6", "taxable_shipping": "0"}])
    ret_df = pd.DataFrame([{
        "gstin": SELLER, "sub_order_num": "S2", "end_customer_state_new": "Uttar Pradesh",
        "total_taxable_sale_value": "200", "tax_amount": "36", "gst_rate": "18",
        "hsn_code": "6109", "quantity": "1", "eco_tcs_gstin": MH_ECO,
        "financial_year": "2026-2027", "month_number": "6"}])
    with zipfile.ZipFile(zpath, "w") as zf:
        sbuf = io.BytesIO()
        with pd.ExcelWriter(sbuf, engine="openpyxl") as xw:
            sales_df.to_excel(xw, sheet_name="tcs_sales", index=False)
        zf.writestr("tcs_sales.xlsx", sbuf.getvalue())
        rbuf = io.BytesIO()
        with pd.ExcelWriter(rbuf, engine="openpyxl") as xw:
            ret_df.to_excel(xw, sheet_name="tcs_sales_return", index=False)
        zf.writestr("tcs_sales_return.xlsx", rbuf.getvalue())

    # GSTR-2B JSON
    g2b = {"rtnprd": "062026", "gstin": SELLER,
           "itcsumm": {"igst": 500, "cgst": 300, "sgst": 300, "cess": 0},
           "docdata": [
               {"doc_type": "B2B", "doc_num": "D1", "gstin": FK_ECO,
                "itc_eligibility": "ELIGIBLE", "igst": 200, "cgst": 100, "sgst": 100, "cess": 0},
               {"doc_type": "B2B", "doc_num": "D2", "gstin": "29BBBBB0000B1Z5",
                "itc_eligibility": "INELIGIBLE", "igst": 100, "cgst": 50, "sgst": 50, "cess": 0},
           ]}
    with open(os.path.join(SAMPLES, "gstr2b_sample.json"), "w", encoding="utf-8") as f:
        json.dump(g2b, f, ensure_ascii=False, indent=2)

    # Portal error report
    err = {"fp": "062026", "error_report": {"code": "RET191240", "msg": "Invalid POS selected"}}
    with open(os.path.join(SAMPLES, "portal_error_sample.json"), "w", encoding="utf-8") as f:
        json.dump(err, f, ensure_ascii=False, indent=2)

    print("samples written to", SAMPLES)


if __name__ == "__main__":
    main()
