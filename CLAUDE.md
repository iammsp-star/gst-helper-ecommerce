# GST Helper for E-Commerce

Short rules for anyone editing this repo:

- Build order: Phase 1 engine -> Phase 2 samples + tests -> Phase 3 Flask app +
  results dashboard -> Phase 4 help page + guided tour -> Phase 5 hosting files.
- Money: round to 2 decimals. JSON numbers: int when whole, else float max 2
  decimals. Compact JSON `,` `:` separators, UTF-8, ensure_ascii=False.
- NEVER DROP DATA SILENTLY: any row/file/state that cannot be processed becomes
  a visible error or warning.
- Use type hints and dataclasses. Keep modules small and focused.
- Commands for Windows users: PowerShell 5.1 syntax (no `&&`).
- .gitignore blocks: .jobs/, real report folders, *.zip, generated gstr1_*.json /
  gstr3b_*.json, *errorReport*.json.
- Tests live in tests/; run with `pytest`. Lint with `flake8` if installed.
- Context: docs/PROJECT-CONTEXT.md (decisions, status, next steps, change log).
