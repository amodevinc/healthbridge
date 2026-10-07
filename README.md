# Healthbridge

> A synthetic-data, asynchronous FHIR R4 ingestion pipeline demonstrating the
> foundations of an interoperable health-data platform.

Healthbridge validates and stores selected FHIR R4 resources with FastAPI,
MongoDB/Beanie, and a standards-aware OIDC/JWT boundary. It also demonstrates
an SMTP document adapter, a local MCP server, and a small operational dashboard.
It exists as an interview-ready proof of engineering practice, not as a clinical
system.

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
    C["FHIR client"] -->|"JWT + FHIR R4 JSON"| API["FastAPI API"]
    KC["Keycloak OIDC"] -->|"Discovery + JWKS"| API
    API -->|"Raw FHIR event"| RP["Redpanda"]
    SMTP["Synthetic SMTP email"] --> MH["MailHog"] --> MC["Mail connector"] --> RP
    MCP["healthbridge-mcp"] -->|"Read timeline"| M
    MCP -->|"Synthetic document"| RP
    RP --> W["Normalizer worker"] -->|"Validate"| FHIR["fhir.resources"]
    FHIR -->|"Async upsert"| M[("MongoDB / Beanie")]
    API -->|"Status metadata + fixed local replays"| D["React cockpit"]
    API -->|"/metrics"| P["Prometheus"]
```

## Quick start

Requirements: Docker Desktop and Docker Compose.

```bash
docker compose up --build -d api worker mailhog mail-connector dashboard
docker compose --profile tools run --rm demo-seed
docker compose --profile tools run --rm demo-mail
```

The seed queues one synthetic patient, observation, and immunization. The mail
command sends one synthetic attachment through MailHog; the connector converts
it to a `DocumentReference` and sends it through the same Redpanda topic. Give
the worker and connector a few seconds, then open the dashboard at
[http://localhost:5173](http://localhost:5173).

The cockpit visualizes the API → queue → worker → MongoDB path, its SMTP and
MCP integrations, and the most recent safe event metadata. Its local replay
buttons reuse fixed synthetic fixture templates; each replay adds only a generated
synthetic trace marker so it remains observable without weakening worker
idempotency. They never accept documents, FHIR JSON, patient identifiers, or any
caller-provided data.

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
npm --prefix dashboard ci
npm --prefix dashboard run build
npm --prefix dashboard test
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
local observability stack, run:

```bash
docker compose up --build api worker otel-collector prometheus grafana mailhog
```

The committed Grafana dashboard tracks ingestion and validation-failure rates.

## Phase 3: integrations and dashboard

`mail-connector` polls MailHog's local capture API. A FHIR JSON attachment is
published as its contained supported resource; any other attachment is preserved
as a synthetic FHIR `DocumentReference`. Add `X-Healthbridge-Patient: <id>` to
associate generic attachments with a patient. It records every MailHog
`Message-ID` in MongoDB before the next poll, making the polling boundary safe
to restart.

The React cockpit calls `GET /status/summary` every 15 seconds. That endpoint
is intentionally public because it returns only aggregate counts, a local-demo
availability flag, and recent resource type/source/timestamp metadata—never
resource bodies, FHIR ids, or patient references. The map highlights the latest
real source path through the system and lets an interviewer inspect each
component's responsibility and security/reliability boundary. FHIR read and
write routes remain protected by the existing OIDC scope checks.

### Local replay controls

`POST /demo/replay/seed` and `POST /demo/replay/email` are development-only
operations routes used by the cockpit. They return `404` unless
`DEMO_CONTROLS_ENABLED=true` and the environment is `development`; they also
require the local `X-Healthbridge-Demo-Key` capability. Docker Compose enables
that capability only for this laptop demo and the frontend bundle uses it only
to trigger the two fixed synthetic fixtures. It is not a production secret or a
general ingestion interface.

Outside the local Compose demo, leave `DEMO_CONTROLS_ENABLED` unset. The routes
then remain unavailable, and all normal FHIR operations continue to fail closed
without valid OIDC credentials and scopes.

### MCP server

The local stdio server exposes three tools:

- `find_patient(query)` searches synthetic patient names and identifiers.
- `get_patient_timeline(patient_id)` reads normalized observations,
  immunizations, and document references.
- `ingest_document(...)` publishes an explicitly acknowledged synthetic document
  through the raw FHIR topic. It fails unless both `MCP_WRITE_ENABLED=true` and
  `synthetic=true` are supplied.

With the stack running, add this local server to an MCP-capable client:

```json
{
  "mcpServers": {
    "healthbridge": {
      "command": "docker",
      "args": ["compose", "--profile", "tools", "run", "--rm", "-T", "mcp"],
      "cwd": "/absolute/path/to/healthbridge"
    }
  }
}
```

The MCP container is not published on a network port, and its write capability
is enabled only in that isolated Compose service. Do not point it at real data
or production infrastructure.

## AI-assisted development

The project uses an explicit contributor guide (`AGENTS.md`) and a tight
prompt → implementation → lint/test loop. AI assists with scaffolding, test cases,
and review; the implementation remains constrained by FHIR validation, explicit auth
rules, reproducible Compose infrastructure, and passing tests. In this phase,
that meant keeping the MCP and SMTP adapters on the same Kafka → normalizer →
Mongo path as the API rather than creating a dashboard-only shortcut, and adding
browser coverage for the dashboard's system-map, fixed replay, disabled-control,
and failure states.
