# Project context

Start with [development status](docs/DEVELOPMENT.md) and [the user guide](README.md). On the original machine, `docs/CONTINUATION.md` contains a richer private handoff, when present; it and private trade reviews are intentionally excluded from Git. Older research plans describe earlier versions. The working v0.4 application uses local SQLite, official daily Bhavcopies and a read-only Kite adapter.

- Preserve the user's local data and manual pins. Keep original ZIPs, versioned inputs, immutable scan/backtest identities and replay of existing records.
- Separate synthetic fixtures and live observations. Preserve true zeros, unavailable values, timestamps, contract expiry/side/strike, lots, baseline scope, data quality and reconnect continuity.
- Keep deterministic calculations independent of external AI. Treat directional behaviour and OI hypotheses as research. Keep order placement outside this application.
- Never print .env contents, account data, tokens, callback queries or raw broker errors. Keep callback request logging disabled. Avoid contacting real Kite from automated tests.
- Use project Python 3.11 on Windows, `.venv\Scripts\python.exe -m unittest discover -s tests -q`, `.venv\Scripts\python.exe -m pip check` and `node --check src/fo_intelligence/web/app.js`. Run `Start.cmd` or `Demo.cmd` on port 8765. Keep test fixtures and server roots separate from real data.
- Update development status after completing a milestone with observed results, limits and the next task. Keep account-specific evidence in the private local handoff, never in Git. Do not stage .env, market databases, recordings, raw conversations or private trade reviews.
