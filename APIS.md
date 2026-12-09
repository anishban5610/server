# API reference

The full, always-current reference lives on the API itself: open the **root URL** of the server
(`http://localhost:5000/` in dev, `https://<your-service>.onrender.com/` in production).

It documents every endpoint (auth, body fields, curl examples, responses, errors), and shows a live
**API active** banner driven by the built-in test suite (`GET /api/selftest`, re-run with `POST /api/selftest`).

- Endpoint docs source: `app/apidocs.py` (a test fails if a route is added without documenting it)
- Self-test checks: `app/selftest.py` (run against a throw-away `<db>_selftest` database that is dropped afterwards)
- Unit/integration tests: `pytest` (see `tests/`)
