# SkyMonét Airways — Security Standards

These rules are mandatory for all generated code, config and deployment scripts.

## 1. Secrets and credentials
- No hardcoded passwords, API keys, tokens, secret keys or cloud credentials anywhere in source code, templates, scripts or commits.
- All secrets are read from environment variables (e.g. `os.environ["FLASK_SECRET_KEY"]`).
- Provide a `.env.example` with placeholder values only. The real `.env` is listed in `.gitignore` and never committed.
- The app refuses to start if a required secret variable is missing.
- No service-account JSON key files in the project. The VM uses its attached service account.

## 2. Input validation (booking and search forms)
- Validate every field on the server side, not only in the browser.
- Passenger name: letters, spaces, hyphens and apostrophes only, 2–50 characters.
- Email: valid email format, max 254 characters.
- Airport codes: exactly 3 uppercase letters and must exist in the flights table.
- Dates: valid ISO date, not in the past.
- Seat: must match the pattern row number + letter (e.g. 12C) and must be free.
- Passenger count: integer 1–9.
- Use parameterized SQL queries only. No string-built SQL.
- Escape all user data in HTML output (Jinja autoescape on). Return clear error messages without stack traces.
- Enable CSRF protection on all POST forms.

## 3. Least-privilege networking (VM firewall)
- Open only TCP 22 (SSH) and the app's HTTP port (TCP 80).
- Never create a rule that allows all ports or all protocols from 0.0.0.0/0.
- Firewall rules apply only to VMs with the network tag `skymonet-web`.
- SSH source range should be restricted to Google IAP (35.235.240.0/20) or my own IP where possible.

## 4. Runtime
- Debug mode is off in production (`FLASK_DEBUG=0`).
- The app runs as a non-root user behind gunicorn, with port 80 binding handled safely (no running as root).
- Dependencies are pinned in `requirements.txt`.
