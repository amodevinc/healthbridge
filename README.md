# Healthbridge

> A synthetic-data, asynchronous FHIR R4 ingestion pipeline demonstrating the
> foundations of an interoperable health-data platform.

Healthbridge validates and stores selected FHIR R4 resources with FastAPI,
MongoDB/Beanie, and a standards-aware OIDC/JWT boundary. It exists as an
interview-ready proof of engineering practice, not as a clinical system.

**Synthetic data only. Never use this project with PHI or production credentials.**

## Phase 1: API foundation

- Python 3.12, FastAPI, Pydantic v2, `uv`, and Ruff
- Async MongoDB persistence with Motor + Beanie
- Strict FHIR R4 validation for `Patient`, `Observation`, `Immunization`, and
  `DocumentReference` via `fhir.resources`
- FHIR-shaped create, read, search (cursor pagination), and delete routes
- OIDC discovery with cached JWKS, RSA-only JWT verification, issuer/audience
  validation, and SMART-style scope guards (`patient/*.read`)
- Keycloak and MongoDB provisioned with Docker Compose
- Prometheus metrics at `/metrics`, structured logs, pytest, and GitHub Actions CI
- Secret-provider boundary with local environment and AWS Secrets Manager adapters
  (the AWS adapter is verified with Moto; no cloud account is required)

## Architecture

```mermaid
flowchart LR
    C["Client / future connector"] -->|"JWT + FHIR R4 JSON"| API["FastAPI API"]
    KC["Keycloak OIDC"] -->|"Discovery + JWKS"| API
    API -->|"Validate"| FHIR["fhir.resources"]
    FHIR -->|"Async upsert"| M[("MongoDB / Beanie")]
    API -->|"/metrics"| P["Prometheus"]
```

## Quick start

Requirements: Docker Desktop and Docker Compose.

```bash
docker compose up --build api worker
```

The API is available at [http://localhost:8002/docs](http://localhost:8002/docs),
Keycloak is at [http://localhost:8081](http://localhost:8081) (`admin` / `admin`),
and metrics are exposed by the API at
[http://localhost:8002/metrics](http://localhost:8002/metrics).

The Compose stack is intentionally secure by default: API routes require an OIDC
access token. In local-only exploratory work, set `AUTH_DISABLED=true` in the API
service. That bypass is never the default and tests cover the regular scope matcher.

### Development

```bash
uv sync --all-groups
uv run ruff check .
uv run pytest
```

To run the API directly against a local MongoDB, export `MONGO_URI` and set
`AUTH_DISABLED=true` only for local development. Native development of QR ingestion
also requires ZBar (`brew install zbar` on macOS, `apt-get install libzbar0` on
Debian/Ubuntu).

## API examples

`POST /fhir/Patient` accepts a FHIR R4 resource. `GET /fhir/Patient/{id}` retrieves
it. Search uses a FHIR-shaped bundle:

```json
{
  "resourceType": "Bundle",
  "type": "searchset",
  "entry": [{ "resource": { "resourceType": "Observation" } }],
  "next_cursor": "..."
}
```

`GET /fhir/Observation?patient={patient-id}` uses the indexed patient reference and
returns a cursor when another page is available.

## Security notes

The validator obtains `jwks_uri` from the configured OIDC discovery document and
caches it briefly. It accepts RSA signatures only, requires `exp`, `iat`, and `sub`,
and verifies both `iss` and `aud`. Authorization is separated from authentication:
routes declare a SMART-style required scope, then the guard checks exact and wildcard
resource/action permissions.

The included Keycloak realm is a development seed. Before a real deployment, replace
the bootstrap credentials, define least-privilege client roles, serve all services
over TLS, and use a managed secret store.

## Phase 2: pipeline and observability

`POST /ingest/fhir` accepts a supported resource as an asynchronous event. The API
publishes the event to `ingest.fhir.raw`; the worker validates and upserts it, records
the content digest to make redelivery safe, retries transient failures, and sends a
poison event to `ingest.fhir.dlq` after three attempts. Trace context is propagated in
Kafka headers from the API into the worker span.

The ingestion adapters are deliberately small and composable:

- `POST /ingest/hapi/patient/{id}` pulls a synthetic `$everything` bundle from the
  public HAPI FHIR R4 test server.
- `POST /ingest/smart-card` accepts a QR image, decodes the `shc:/` numeric payload,
  verifies its compressed JWS against the issuer JWKS, then queues the embedded FHIR
  bundle. Only use publicly licensed test cards.

Redpanda and the normalizer worker run with the quick-start command above. To add the
local observability/mail stack, run:

```bash
docker compose up --build api worker otel-collector prometheus grafana mailhog
```

The committed Grafana dashboard tracks ingestion and validation-failure rates.

## Roadmap

Phase 3 adds an MCP server, a synthetic document connector, and a small status
dashboard.

## AI-assisted development

The project uses an explicit contributor guide (`AGENTS.md`) and a tight
prompt → implementation → lint/test loop. AI assists with scaffolding, test cases,
and review; the implementation remains constrained by FHIR validation, explicit auth
rules, reproducible Compose infrastructure, and passing tests.
