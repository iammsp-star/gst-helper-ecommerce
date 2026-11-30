# Deploy Guide — GST Helper for E-Commerce

## Option 1: Render (recommended)

1. Fork or push this repository to GitHub.
   - Do NOT commit real business data. `.gitignore` blocks `.jobs/`, report
     folders, `*.zip`, `gstr1_*.json`, `gstr3b_*.json`, `*errorReport*.json`.
2. Log in to Render → **New + → Web Service** → connect your GitHub repo.
3. Render detects `render.yaml` and pre-fills:
   - Runtime: Python
   - Build command: `pip install -r requirements.txt`
   - Start command: `waitress-serve --host 0.0.0.0 --port $PORT web_app:APP`
4. Add environment variable `GST_HELPER_SECRET_KEY` with any long random value
   (used for Flask sessions/flash messages).
5. Click **Create Web Service**. When the build finishes, open the service URL.
6. Use the app: upload reports or paste a server folder path, choose the return
   period, download GSTR-1 / GSTR-3B JSON and B2CS CSV.

Notes:
- The Render disk is ephemeral: `.jobs/` contents vanish on redeploy. Always
  download the JSON results.
- No database is used; everything is file-based per job.

## Option 2: Local Windows server (PowerShell 5.1)

```powershell
python -m pip install -r requirements.txt
.\run.bat
```

Open http://127.0.0.1:5000. `run.bat` installs requirements then starts
waitress on port 5000.

To run on your network instead of localhost, change `run.bat`:
`waitress-serve --host 0.0.0.0 --port 5000 web_app:APP`

## Option 3: Production WSGI

`web_app.APP` is the Flask WSGI application; serve it with waitress, gunicorn
(Unix), or any WSGI host:

```powershell
waitress-serve --host 0.0.0.0 --port 5000 web_app:APP
```

## Troubleshooting

- "No period could be detected": type the period manually in MMYYYY form
  (e.g. `062026`).
- Files listed as ignored: they are PDFs/images inside zips, over 200 MB, or
  not recognised report types — check the file list on the results page.
- GSTIN mismatch error: the seller GSTIN must be identical on every platform
  report.
