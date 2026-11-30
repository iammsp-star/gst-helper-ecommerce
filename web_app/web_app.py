"""web_app.py — Flask app: upload/scan, run the GST pipeline, results dashboard."""

from __future__ import annotations

import json
import os
import uuid

from flask import (Flask, abort, flash, redirect, render_template, request,
                   send_file, url_for)

from gst_autodetect import (DetectedFile, detect_uploaded, scan_folder,
                            KIND_IGNORED, KIND_UNKNOWN)
from gst_builder import (resolve_period, filter_files, process_platforms,
                         consolidate, check_gstin_consistency, build_gstr1_payload)
from gst3b_builder import (parse_gstr2b, build_gstr3b, gstr3b_checks,
                           GSTR2BData)
from gst_portal_rules import check_gstr1_payload
from gst_processor import b2cs_csv

APP = Flask(__name__)
APP.secret_key = os.environ.get("GST_HELPER_SECRET_KEY", "dev-secret-change-me")
JOBS_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".jobs")
MAX_CONTENT_LENGTH = 500 * 1024 * 1024  # 500 MB upload cap


def _job_dir(job_id: str) -> str:
    return os.path.join(JOBS_ROOT, job_id)


def _compact_json(obj) -> str:
    """Compact JSON, UTF-8, ensure_ascii=False, whole numbers as ints."""
    from gst3b_builder import _json_numbers
    return json.dumps(_json_numbers(obj), ensure_ascii=False, separators=(",", ":"))


def _write_json(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(_compact_json(obj))


def _detect_from_uploads(files) -> list[DetectedFile]:
    found: list[DetectedFile] = []
    for f in files:
        if not f or f.filename == "":
            continue
        data = f.read()
        found.append(detect_uploaded(f.filename, data))
    return found


def _run_pipeline(files: list[DetectedFile], user_period: str | None,
                  gstr2b_bytes: bytes | None) -> dict:
    period, period_source, info_msgs = resolve_period(files, user_period)
    kept, excluded, dup_warn = filter_files(files, period)
    statuses = process_platforms(kept, period)
    seller_gstin, consistent, gstin_errors = check_gstin_consistency(statuses)
    result = consolidate(statuses, period, period_source)
    result.excluded = excluded
    if not result.seller_gstin:
        result.seller_gstin = seller_gstin
    result.errors.extend(gstin_errors)
    if not consistent:
        result.errors.append("Seller GSTIN differs across platforms.")

    payload = build_gstr1_payload(result, result.seller_gstin or "")
    portal_checks = check_gstr1_payload(payload)

    gstr2b: GSTR2BData | None = None
    gstr3b_root = None
    gstr3b_msgs: list[str] = []
    if gstr2b_bytes:
        gstr2b = parse_gstr2b(gstr2b_bytes)
        gstr3b_root = build_gstr3b(result.seller_gstin or "", period,
                                   result.b2cs,
                                   {pos: [_b2cl_dict(inv) for inv in invs]
                                    for pos, invs in result.b2cl.items()},
                                   gstr2b)
        gstr3b_msgs = gstr3b_checks(gstr3b_root, gstr2b)

    csv_text = b2cs_csv(result.b2cs)

    return {
        "period": period,
        "period_source": period_source,
        "infos": info_msgs,
        "seller_gstin": result.seller_gstin,
        "gstin_consistent": consistent,
        "errors": result.errors,
        "warnings": result.warnings,
        "excluded": result.excluded,
        "dup_warning": dup_warn,
        "processed_any": result.processed_any,
        "platforms": {p: _platform_summary(st) for p, st in result.platforms.items()},
        "files": _file_summaries(files, kept),
        "ignored": [{"source": f.source, "messages": f.messages, "size": f.size}
                    for f in files if f.kind == KIND_IGNORED],
        "unknown": [{"source": f.source, "messages": f.messages, "size": f.size}
                    for f in files if f.kind == KIND_UNKNOWN],
        "b2cs": result.b2cs,
        "b2cl": {pos: [_b2cl_dict(inv) for inv in invs]
                 for pos, invs in result.b2cl.items()},
        "hsn": [_hsn_dict(h) for h in result.hsn],
        "series": result.series,
        "gstr1_payload": payload,
        "portal_checks": portal_checks,
        "gstr2b": {"period": gstr2b.period, "gstin": gstr2b.gstin,
                   "itc_sum": gstr2b.itc_sum, "docs": gstr2b.docs} if gstr2b else None,
        "gstr3b": gstr3b_root,
        "gstr3b_messages": gstr3b_msgs,
        "csv": csv_text,
    }


def _platform_summary(st) -> dict:
    return {"status": st.status, "detail": st.detail, "files": st.files,
            "gstin": st.gstin, "messages": st.messages, "errors": st.errors,
            "b2cs": len(st.records), "b2cl": len(st.b2cl), "hsn": len(st.hsn),
            "docs": len(st.docs)}


def _file_summaries(all_files, kept) -> list[dict]:
    kept_sources = {id(f) for f in kept}
    out = []
    for f in all_files:
        out.append({"source": f.source, "kind": f.kind, "platform": f.platform,
                    "period_hint": f.period_hint, "size": f.size,
                    "messages": f.messages, "kept": id(f) in kept_sources})
    return out


def _b2cl_dict(inv) -> dict:
    return {"inum": inv.inum, "idt": inv.idt, "val": inv.val, "pos": inv.pos,
            "rate": inv.rate, "txval": inv.txval, "iamt": inv.iamt,
            "camt": inv.camt, "samt": inv.samt, "csamt": inv.csamt,
            "etin": inv.etin}


def _hsn_dict(h) -> dict:
    return {"hsn": h.hsn, "uqc": h.uqc, "qty": h.qty, "txval": h.txval,
            "iamt": h.iamt, "camt": h.camt, "samt": h.samt, "csamt": h.csamt,
            "rt": h.rate, "source_file": h.source_file}


@APP.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        user_period = request.form.get("period", "").strip() or None
        folder = request.form.get("folder", "").strip()
        files = request.files.getlist("files")
        gstr2b_file = request.files.get("gstr2b")

        found: list[DetectedFile] = _detect_from_uploads(files)
        if folder:
            if os.path.isdir(folder):
                found.extend(scan_folder(folder))
            else:
                flash(f"Folder not found: {folder}", "error")
                return redirect(url_for("index"))

        gstr2b_bytes = gstr2b_file.read() if gstr2b_file and gstr2b_file.filename else None

        try:
            job = _run_pipeline(found, user_period, gstr2b_bytes)
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("index"))

        job_id = uuid.uuid4().hex
        jd = _job_dir(job_id)
        os.makedirs(os.path.join(jd, "outputs"), exist_ok=True)
        _write_json(os.path.join(jd, "outputs", "result.json"), job)
        if job.get("gstr1_payload"):
            _write_json(os.path.join(jd, "outputs", "gstr1.json"),
                        job["gstr1_payload"])
        if job.get("gstr3b"):
            _write_json(os.path.join(jd, "outputs", "gstr3b.json"), job["gstr3b"])
        with open(os.path.join(jd, "outputs", "b2cs.csv"), "w", encoding="utf-8", newline="") as fh:
            fh.write(job["csv"])

        return redirect(url_for("results", job_id=job_id))

    return render_template("index.html")


@APP.route("/results/<job_id>")
def results(job_id: str):
    path = os.path.join(_job_dir(job_id), "outputs", "result.json")
    if not os.path.exists(path):
        abort(404)
    with open(path, encoding="utf-8") as fh:
        job = json.load(fh)
    return render_template("results.html", job_id=job_id, job=job)


@APP.route("/download/<job_id>/<name>")
def download(job_id: str, name: str):
    if name not in ("gstr1.json", "gstr3b.json", "b2cs.csv", "result.json"):
        abort(404)
    path = os.path.join(_job_dir(job_id), "outputs", name)
    if not os.path.exists(path):
        abort(404)
    mimetype = "text/csv" if name.endswith(".csv") else "application/json"
    return send_file(path, mimetype=mimetype, as_attachment=True,
                     download_name=name)


@APP.route("/help")
def help_page():
    return render_template("help.html")


@APP.route("/tour")
def tour():
    return render_template("tour.html")


if __name__ == "__main__":
    os.makedirs(JOBS_ROOT, exist_ok=True)
    APP.run(host="127.0.0.1", port=5000, debug=True)
