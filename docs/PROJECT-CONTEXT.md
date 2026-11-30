# Project Context — GST Helper for E-Commerce

## What we build
A web app (Flask 3, plain HTML/CSS/vanilla JS) that turns Indian marketplace
seller tax reports (Amazon MTR/RTF, Flipkart GSTR return report + Sales Report,
Meesho TCS zips) plus the GST portal GSTR-2B JSON into GST-portal-ready
GSTR-1 and GSTR-3B JSON files. No database. No JS framework.

## Tech stack
Python 3.12+, Flask 3, pandas 2, openpyxl 3.1, werkzeug 3, waitress 3.
Modules: web_app.py, gst_autodetect.py, gst_parsers.py, gst_ext_parsers.py,
gst_builder.py, gst3b_builder.py, gst_portal_rules.py, gst_processor.py.

## Layout
web_app/        Flask app, templates/, static/ (css/js)
tests/          pytest suite
samples/        synthetic sample files ONLY
docs/           PROJECT-CONTEXT.md
.jobs/          per-run job folders (ignored by git)

## Decisions
- New visual design distinct from the original (dark slate + teal accent,
  card-based results dashboard).
- All money in JSON: int when whole, else float max 2 decimals; compact JSON,
  UTF-8, ensure_ascii=False.
- Period from user input (MMYYYY) or auto-detected; mismatched files are
  excluded with visible warnings — never silently dropped.
- State normalisation covers Flipkart IN-XX codes, Meesho misspellings, and
  retired Daman & Diu code 25 -> 26.

## Status
All 5 phases complete. Engine, samples+tests, Flask web app, help/tour, and
hosting files are done. 25 tests pass; flake8 clean.

## Next steps
None — project complete. Optional: add more platform edge-case tests.

## Change log (newest first)
- 2026-11-30: All phases complete. Flask app + results dashboard, help page,
  guided tour, render.yaml, run.bat, README, DEPLOY_GUIDE added. 25 tests
  pass; flake8 clean.
- 2026-11-30: Phase 5 hosting files (render.yaml, run.bat, README.md,
  DEPLOY_GUIDE.md).
- 2026-11-30: Phase 4 help page + guided tour.
- 2026-11-30: Phase 3 Flask web app + results dashboard.
- 2026-11-30: Phase 2 synthetic samples + 25 passing tests.
- 2026-11-30: Phase 1 engine modules complete.
- 2026-11-30: Project scaffold created (CLAUDE.md, PROJECT-CONTEXT.md,
  .gitignore, requirements.txt, folder layout).
