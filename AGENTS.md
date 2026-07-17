# Healthbridge contributor guide

Healthbridge is a synthetic-data-only demonstration of an asynchronous FHIR R4
ingestion service. It is intentionally small enough to explain in an interview,
while its seams should resemble a production service.

- Never add or use real PHI. Fixtures must remain synthetic or publicly licensed
  test data.
- Keep API paths FHIR-shaped and validate every write through `fhir.resources`.
- Authentication must fail closed when `AUTH_DISABLED=false`; the development
  bypass exists only for local tests and is never a deployment default.
- Run `uv run ruff check .` and `uv run pytest` after Python changes.
- Keep infrastructure runnable with `docker compose up --build`.
