<<<<<<< HEAD
# GST Helper for E-Commerce

Web app that turns Indian marketplace seller tax reports (Amazon, Flipkart,
Meesho) plus the GST portal's GSTR-2B JSON into GST-portal-ready **GSTR-1** and
**GSTR-3B** JSON files.

## Live app

Deployed on Render: set `GST_HELPER_SECRET_KEY` and open the Render service URL
(see DEPLOY_GUIDE.md). Replace this placeholder with your Render URL after the
first deploy.

Stack: Python 3.12, Flask 3, pandas 2, openpyxl 3.1, waitress 3. No database,
no JavaScript framework (plain HTML/CSS/vanilla JS).

## File layout

```
web_app.py              Flask app + routes
gst_autodetect.py       folder / upload scan, zip expansion, fingerprinting, period hints
gst_parsers.py          state normalisation, TaxRecord, platform parsers
gst_ext_parsers.py      HSN reconciliation, document series (Table 13), B2CL grouping
gst_builder.py          pipeline: period, de-dup, platform status, GSTR-1 payload
gst3b_builder.py        GSTR-2B parser, GSTR-3B builder, pre-upload checks
gst_portal_rules.py     GST master data + pre-upload rule checks (standalone)
gst_processor.py        B2CS CSV for the GST offline tool
web_app/                templates/ and static/ (dark design)
tests/                  pytest suite (synthetic files only)
samples/                synthetic sample files only
.jobs/                  per-run job folders (never committed)
```

## Run locally (Windows, PowerShell 5.1)

```powershell
python -m pip install -r requirements.txt
.\run.bat
```

Then open http://127.0.0.1:5000. Paste a folder path containing your reports or
upload files, type the return period (MMYYYY, optional), and download the
GSTR-1 JSON, GSTR-3B JSON and B2CS CSV.

## Run the tests

```powershell
python -m pytest tests/
```

## Deploy on Render

1. Push this repo to GitHub (`.gitignore` keeps real data out).
2. Create a new **Web Service** on Render, connect the repo.
3. Render picks up `render.yaml` (Python env, `pip install -r requirements.txt`,
   `waitress-serve --host 0.0.0.0 --port $PORT web_app:APP`).
4. Set `GST_HELPER_SECRET_KEY` in the environment (render.yaml generates one).
5. Open the service URL. Jobs live in the ephemeral disk; downloaded JSONs are
   the only outputs to keep.

See DEPLOY_GUIDE.md for the full step-by-step.

## Rules (short version)

- Period: MMYYYY; files for other months are excluded with a warning — nothing
  is dropped silently.
- Money: whole numbers as ints, max 2 decimals otherwise; compact JSON, UTF-8.
- Never commit real business data: `.jobs/`, report folders, `*.zip`,
  `gstr1_*.json`, `gstr3b_*.json`, `*errorReport*.json` are gitignored.

Details: docs/PROJECT-CONTEXT.md.
=======
# GST-helper
>>>>>>> 6f8f47af210dc7d39b9af4fa5c00b584517f2a23
