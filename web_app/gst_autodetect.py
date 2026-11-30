"""gst_autodetect.py — scan folders/uploads, expand zips, fingerprint files by
content, and derive period hints (MMYYYY)."""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

MAX_ZIP_DEPTH = 3
MAX_FILE_BYTES = 200 * 1024 * 1024
IGNORED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".docx"}
ZIP_ARROW = "\u25b8"  # ▸

# --------------------------------------------------------------------------- #
# Kinds / platforms
# --------------------------------------------------------------------------- #
KIND_AMAZON_MTR = "amazon_mtr"
KIND_AMAZON_RTF = "amazon_rtf"
KIND_FLIPKART_GSTR = "flipkart_gstr"
KIND_FLIPKART_SALES = "flipkart_sales"
KIND_MEESHO_INVOICES = "meesho_invoices"
KIND_MEESHO_SALES = "meesho_sales"
KIND_MEESHO_RETURNS = "meesho_returns"
KIND_GSTR2B = "gstr2b"
KIND_PORTAL_ERROR = "portal_error_report"
KIND_IGNORED = "ignored"
KIND_UNKNOWN = "unknown"

PLATFORM_AMAZON = "amazon"
PLATFORM_FLIPKART = "flipkart"
PLATFORM_MEESHO = "meesho"
PLATFORM_GST_PORTAL = "gst_portal"
PLATFORM_NONE = "none"

MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_RE_FILENAME_MONTH_YEAR = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_ ](\d{4})\b",
    re.I,
)
_RE_DATE_RANGE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_RE_MEESHO_ZIP_MONTH = re.compile(r"_(\d{1,2})_(\d{4})\b")


@dataclass
class DetectedFile:
    kind: str
    platform: str
    source: str
    path: str | None = None
    data: bytes | None = None
    period_hint: str | None = None
    messages: list[str] = field(default_factory=list)
    size: int = 0
    sheets: list[str] | None = None
    columns: list[str] | None = None
    is_zip_member: bool = False

    @property
    def is_recognised(self) -> bool:
        return self.kind not in (KIND_IGNORED, KIND_UNKNOWN)


# --------------------------------------------------------------------------- #
# Reading helpers (headers only, so big files are cheap to fingerprint)
# --------------------------------------------------------------------------- #
def _excel_sheets_columns(data: bytes) -> dict[str, list[str]]:
    """Return {sheet_name: [column names]} reading only row 0 of each sheet."""
    out: dict[str, list[str]] = {}
    with io.BytesIO(data) as buf:
        xlf = pd.ExcelFile(buf)
        for sheet in xlf.sheet_names:
            try:
                df = pd.read_excel(xlf, sheet_name=sheet, nrows=0, dtype=str)
                out[sheet] = [str(c) for c in df.columns]
            except Exception:
                out[sheet] = []
    return out


def _csv_columns(data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1", errors="replace")
    first_line = text.splitlines()[0] if text.splitlines() else ""
    return [c.strip() for c in first_line.split(",")]


def _load_json(data: bytes) -> Any:
    return json.loads(data.decode("utf-8-sig"))


# --------------------------------------------------------------------------- #
# Period hints
# --------------------------------------------------------------------------- #
def _meesho_period(month_number: Any, financial_year: Any) -> str | None:
    try:
        month = int(float(month_number))
    except (TypeError, ValueError):
        return None
    fy = str(financial_year or "")
    m = re.match(r"(\d{4})\s*[-/]\s*(\d{4})", fy)
    if not m:
        return None
    first_year = int(m.group(1))
    year = first_year if month >= 4 else first_year + 1
    return f"{month:02d}{year}"


def _period_from_filename(filename: str) -> str | None:
    base = os.path.basename(filename)
    m = _RE_FILENAME_MONTH_YEAR.search(base)
    if m:
        return f"{MONTH_NAMES[m.group(1).lower()[:3]]:02d}{m.group(2)}"
    m = _RE_DATE_RANGE.search(base)
    if m:
        return f"{m.group(2)}{m.group(1)}"
    m = _RE_MEESHO_ZIP_MONTH.search(base)
    if m:
        return f"{int(m.group(1)):02d}{m.group(2)}"
    return None


# --------------------------------------------------------------------------- #
# Fingerprinting
# --------------------------------------------------------------------------- #
def _fingerprint_excel(sheets_columns: dict[str, list[str]],
                       first_non_help_columns: list[str] | None,
                       basename: str) -> str | None:
    sheets = list(sheets_columns.keys())

    if "GSTIN" in sheets and "B2C Small" in sheets:
        return KIND_AMAZON_RTF

    for sheet in sheets:
        if sheet in ("Section 7(A)(2) in GSTR-1",
                     "Section 7(B)(2) in GSTR-1"):
            return KIND_FLIPKART_GSTR

    if "Sales Report" in sheets:
        cols = sheets_columns["Sales Report"]
        if any(c in cols for c in ("Buyer Invoice ID", "Event Type")):
            return KIND_FLIPKART_SALES

    if "Invoice_Info" in sheets and "Invoice No." in sheets_columns["Invoice_Info"]:
        return KIND_MEESHO_INVOICES

    if first_non_help_columns:
        needed = {"gstin", "sub_order_num", "end_customer_state_new",
                  "total_taxable_sale_value"}
        lowered = {c.lower().strip() for c in first_non_help_columns}
        if needed <= lowered:
            is_return = "return" in os.path.splitext(basename)[0].lower()
            return KIND_MEESHO_RETURNS if is_return else KIND_MEESHO_SALES

    return None


def _fingerprint_csv(columns: list[str]) -> str | None:
    colset = set(columns)
    if ("Transaction Type" in colset and "Invoice Number" in colset
            and ("Seller Gstin" in colset or "Ship To State" in colset)):
        return KIND_AMAZON_MTR
    return None


def _fingerprint_json(root: Any) -> str | None:
    if not isinstance(root, dict):
        return None
    if isinstance(root.get("error_report"), dict):
        return KIND_PORTAL_ERROR

    data_block = root.get("data")
    if not isinstance(data_block, dict):
        data_block = {}

    docdata = root.get("docdata")
    if docdata is None and isinstance(data_block, dict):
        docdata = data_block.get("docdata")
    rtnprd = root.get("rtnprd")
    if rtnprd is None and isinstance(data_block, dict):
        rtnprd = data_block.get("rtnprd")
    itcsumm = root.get("itcsumm")
    if itcsumm is None and isinstance(data_block, dict):
        itcsumm = data_block.get("itcsumm")

    # GSTR-2B: docdata present (dict or list), or rtnprd with itcsumm/docdata.
    if isinstance(docdata, (dict, list)):
        return KIND_GSTR2B
    if rtnprd is not None and (isinstance(itcsumm, dict) or isinstance(docdata, (dict, list))):
        return KIND_GSTR2B

    if isinstance(root.get("gstin"), str) and isinstance(root.get("fp"), str):
        if "hash" in root:
            return KIND_IGNORED
    if isinstance(root.get("gstin"), str) and isinstance(root.get("ret_period"), str):
        return KIND_IGNORED

    return None


# --------------------------------------------------------------------------- #
# Public detection
# --------------------------------------------------------------------------- #
def detect_file(source: str, data: bytes | None = None,
                path: str | None = None) -> DetectedFile:
    """Fingerprint one file (bytes or on-disk path) and return a DetectedFile."""
    size = len(data) if data is not None else (os.path.getsize(path) if path else 0)
    ext = os.path.splitext(source)[1].lower()
    basename = os.path.basename(source)

    if size > MAX_FILE_BYTES:
        return DetectedFile(
            KIND_IGNORED, PLATFORM_NONE, source, path=path, data=data, size=size,
            messages=[f"File is {size / (1024 * 1024):.0f} MB, over the 200 MB limit — ignored."],
        )

    if ext in IGNORED_EXTENSIONS:
        return DetectedFile(KIND_IGNORED, PLATFORM_NONE, source, path=path, data=data,
                            size=size, messages=["Not a report file — ignored."])

    if data is None and path:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            return DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, source, path=path, size=size,
                                messages=[f"Could not read file: {exc}"])

    if data is None:
        return DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, source, path=path, size=size,
                            messages=["No content to read."])

    kind = KIND_UNKNOWN
    platform = PLATFORM_NONE
    sheets: list[str] | None = None
    columns: list[str] | None = None
    messages: list[str] = []

    try:
        if ext in (".xlsx", ".xls"):
            sheets_columns = _excel_sheets_columns(data)
            sheets = list(sheets_columns.keys())
            first_non_help = None
            for sh in sheets:
                if sh.lower() != "help":
                    first_non_help = sheets_columns[sh]
                    break
            kind = _fingerprint_excel(sheets_columns, first_non_help, basename) or KIND_UNKNOWN
            columns = first_non_help
            platform = _platform_for(kind)
            if kind == KIND_MEESHO_SALES and "tcs_sales" not in basename.lower():
                messages.append("Meesho file does not follow the tcs_sales naming — "
                                "keep Meesho's original file names to avoid mix-ups.")
        elif ext == ".csv":
            columns = _csv_columns(data)
            kind = _fingerprint_csv(columns) or KIND_UNKNOWN
            platform = _platform_for(kind)
        elif ext == ".json":
            root = _load_json(data)
            kind = _fingerprint_json(root) or KIND_UNKNOWN
            platform = _platform_for(kind)
            if kind == KIND_GSTR2B:
                columns = list(root.keys()) if isinstance(root, dict) else None
        else:
            kind = KIND_UNKNOWN
            messages.append("File type not recognised as a marketplace or GST-portal report.")
    except Exception as exc:  # noqa: BLE001 — fingerprinting must never crash the scan
        kind = KIND_UNKNOWN
        messages.append(f"Could not identify file type: {exc}")

    period_hint = _period_hint(kind, data, ext, basename) if kind != KIND_UNKNOWN else None
    if period_hint is None:
        period_hint = _period_from_filename(basename)

    return DetectedFile(kind, platform, source, path=path, data=data,
                        period_hint=period_hint, messages=messages, size=size,
                        sheets=sheets, columns=columns)


def _platform_for(kind: str) -> str:
    if kind.startswith("amazon"):
        return PLATFORM_AMAZON
    if kind.startswith("flipkart"):
        return PLATFORM_FLIPKART
    if kind.startswith("meesho"):
        return PLATFORM_MEESHO
    if kind in (KIND_GSTR2B, KIND_PORTAL_ERROR):
        return PLATFORM_GST_PORTAL
    return PLATFORM_NONE


def _mode_month_year_from_dates(series: pd.Series) -> str | None:
    """Most common MMYYYY from a date-like series, else None."""
    parsed = pd.to_datetime(series, errors="coerce", dayfirst=True)
    valid = parsed.dropna()
    if valid.empty:
        return None
    stamps = valid.dt.strftime("%m%Y")
    mode = stamps.mode()
    if mode.empty:
        return None
    return str(mode.iloc[0])


def _period_hint(kind: str, data: bytes | None, ext: str, basename: str) -> str | None:
    if data is None:
        return None
    try:
        if kind == KIND_AMAZON_MTR:
            columns = _csv_columns(data)
            text = data.decode("utf-8-sig", errors="replace")
            date_col = "Invoice Date" if "Invoice Date" in columns else ("Order Date" if "Order Date" in columns else None)
            if date_col:
                df = pd.read_csv(io.StringIO(text), usecols=[date_col], dtype=str)
                return _mode_month_year_from_dates(df[date_col])
            return None
        if kind == KIND_FLIPKART_SALES:
            columns = _csv_columns(data)
            text = data.decode("utf-8-sig", errors="replace")
            date_col = "Buyer Invoice Date" if "Buyer Invoice Date" in columns else ("Order Date" if "Order Date" in columns else None)
            if date_col:
                df = pd.read_csv(io.StringIO(text), usecols=[date_col], dtype=str)
                return _mode_month_year_from_dates(df[date_col])
            return None
        if kind == KIND_MEESHO_INVOICES:
            sheets_columns = _excel_sheets_columns(data)
            for sh, cols in sheets_columns.items():
                if sh.lower() != "help" and "Order Date" in cols:
                    df = pd.read_excel(io.BytesIO(data), sheet_name=sh, usecols=["Order Date"])
                    return _mode_month_year_from_dates(df["Order Date"])
            return None
        if kind in (KIND_MEESHO_SALES, KIND_MEESHO_RETURNS):
            sheets_columns = _excel_sheets_columns(data)
            for sh, cols in sheets_columns.items():
                if sh.lower() == "help":
                    continue
                if {"month_number", "financial_year"} <= set(cols):
                    df = pd.read_excel(io.BytesIO(data), sheet_name=sh,
                                       usecols=["month_number", "financial_year"])
                    row = df.dropna().iloc[0] if not df.dropna().empty else None
                    if row is not None:
                        return _meesho_period(row["month_number"], row["financial_year"])
            return None
        if kind == KIND_GSTR2B:
            root = _load_json(data)
            rtnprd = root.get("rtnprd") or (root.get("data") or {}).get("rtnprd")
            if rtnprd is not None:
                return str(rtnprd)
            return None
        if kind == KIND_PORTAL_ERROR:
            root = _load_json(data)
            return str(root.get("fp")) if root.get("fp") else None
    except Exception:  # noqa: BLE001
        return None
    return None


def _year_from_csv_text(text: str, date_col: str) -> str | None:
    for line in text.splitlines()[:50]:
        m = _RE_DATE_RANGE.search(line)
        if m:
            return m.group(1)
    return None


def _year_from_excel_text(data: bytes, sheet: str) -> str | None:
    try:
        df = pd.read_excel(io.BytesIO(data), sheet_name=sheet, nrows=20, dtype=str)
        text = " ".join(df.astype(str).stack().tolist())
        m = _RE_DATE_RANGE.search(text)
        return m.group(1) if m else None
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Folder scan + zip expansion
# --------------------------------------------------------------------------- #
def scan_folder(folder: str) -> list[DetectedFile]:
    """Recursively scan a folder and return detected files (zips expanded)."""
    found: list[DetectedFile] = []
    _walk_folder(folder, "", found, depth=0)
    return found


def _walk_folder(folder: str, prefix: str, found: list[DetectedFile], depth: int) -> None:
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError as exc:
        found.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, folder,
                                  messages=[f"Cannot open folder: {exc}"]))
        return

    pdf_in_zip = 0
    zip_name = ""

    for entry in entries:
        display = f"{prefix}{entry.name}"
        if entry.is_dir(follow_symlinks=False):
            _walk_folder(entry.path, f"{display}/", found, depth)
            continue

        if not entry.is_file(follow_symlinks=False):
            continue

        if entry.name.lower().endswith(".zip") and depth < MAX_ZIP_DEPTH:
            zip_name = entry.name
            members, pdf_count = _expand_zip(entry.path, f"{entry.name} {ZIP_ARROW} ", depth + 1)
            pdf_in_zip += pdf_count
            found.extend(members)
            continue

        try:
            size = entry.stat().st_size
        except OSError as exc:
            found.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, display,
                                      messages=[f"Cannot stat file: {exc}"]))
            continue

        if size > MAX_FILE_BYTES:
            found.append(DetectedFile(KIND_IGNORED, PLATFORM_NONE, display, size=size,
                                      messages=["File is over 200 MB — ignored and never read."]))
            continue

        ext = os.path.splitext(entry.name)[1].lower()
        if ext in IGNORED_EXTENSIONS:
            found.append(DetectedFile(KIND_IGNORED, PLATFORM_NONE, display, size=size,
                                      messages=["Not a report file — ignored."]))
            continue

        found.append(detect_file(display, path=entry.path))

    if pdf_in_zip and zip_name:
        found.append(DetectedFile(
            KIND_IGNORED, PLATFORM_NONE,
            f"{zip_name} {ZIP_ARROW} (PDF invoice copies)",
            messages=[f"{pdf_in_zip} PDF invoice copy/copies inside {zip_name} — ignored, shown once."],
        ))


def _expand_zip(zip_path: str, prefix: str, depth: int) -> tuple[list[DetectedFile], int]:
    members: list[DetectedFile] = []
    pdf_count = 0
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for name in zf.namelist():
                if name.endswith("/") or name.startswith("__MACOSX/"):
                    continue
                ext = os.path.splitext(name)[1].lower()
                display = f"{prefix}{name}"
                if ext == ".zip" and depth < MAX_ZIP_DEPTH:
                    try:
                        inner = zf.read(name)
                        inner_members, inner_pdfs = _expand_zip_from_bytes(
                            inner, f"{os.path.basename(zip_path)} {ZIP_ARROW} {name} {ZIP_ARROW} ", depth + 1)
                        members.extend(inner_members)
                        pdf_count += inner_pdfs
                    except Exception as exc:  # noqa: BLE001
                        members.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, display,
                                                    messages=[f"Cannot read nested zip: {exc}"]))
                    continue
                if ext == ".pdf":
                    pdf_count += 1
                    continue
                try:
                    data = zf.read(name)
                except Exception as exc:  # noqa: BLE001
                    members.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, display,
                                                messages=[f"Cannot read zip member: {exc}"]))
                    continue
                if len(data) > MAX_FILE_BYTES:
                    members.append(DetectedFile(KIND_IGNORED, PLATFORM_NONE, display,
                                                size=len(data),
                                                messages=["File is over 200 MB — ignored and never read."]))
                    continue
                if ext in IGNORED_EXTENSIONS:
                    members.append(DetectedFile(KIND_IGNORED, PLATFORM_NONE, display,
                                                size=len(data),
                                                messages=["Not a report file — ignored."]))
                    continue
                members.append(detect_file(display, data=data))
    except (zipfile.BadZipFile, OSError) as exc:
        members.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE,
                                    f"{os.path.basename(zip_path)} (zip)",
                                    messages=[f"Cannot open zip: {exc}"]))
    return members, pdf_count


def _expand_zip_from_bytes(data: bytes, prefix: str, depth: int) -> tuple[list[DetectedFile], int]:
    members: list[DetectedFile] = []
    pdf_count = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in zf.namelist():
                if name.endswith("/") or name.startswith("__MACOSX/"):
                    continue
                ext = os.path.splitext(name)[1].lower()
                display = f"{prefix}{name}"
                if ext == ".zip" and depth < MAX_ZIP_DEPTH:
                    inner = zf.read(name)
                    inner_members, inner_pdfs = _expand_zip_from_bytes(
                        inner, f"{prefix}{name} {ZIP_ARROW} ", depth + 1)
                    members.extend(inner_members)
                    pdf_count += inner_pdfs
                    continue
                if ext == ".pdf":
                    pdf_count += 1
                    continue
                try:
                    member_data = zf.read(name)
                except Exception as exc:  # noqa: BLE001
                    members.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE, display,
                                                messages=[f"Cannot read zip member: {exc}"]))
                    continue
                if len(member_data) > MAX_FILE_BYTES:
                    members.append(DetectedFile(KIND_IGNORED, PLATFORM_NONE, display,
                                                size=len(member_data),
                                                messages=["File is over 200 MB — ignored and never read."]))
                    continue
                if ext in IGNORED_EXTENSIONS:
                    members.append(DetectedFile(KIND_IGNORED, PLATFORM_NONE, display,
                                                size=len(member_data),
                                                messages=["Not a report file — ignored."]))
                    continue
                members.append(detect_file(display, data=member_data))
    except (zipfile.BadZipFile, OSError) as exc:
        members.append(DetectedFile(KIND_UNKNOWN, PLATFORM_NONE,
                                    "(nested zip)",
                                    messages=[f"Cannot open nested zip: {exc}"]))
    return members, pdf_count


def detect_uploaded(filename: str, data: bytes) -> DetectedFile:
    """Detect one user-uploaded file."""
    return detect_file(filename, data=data)
