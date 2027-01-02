# Healthbridge

**Can a late delivery undo a correction?** A synthetic FHIR Observation changes from 12 to 18. When the original 12 arrives again, the worker skips it. Add one note to that same request and **12 overwrites 18**.

<a href="https://amodevinc.github.io/amodevinc/healthbridge/">
  <picture>
    <source media="(max-width: 640px)" srcset="https://raw.githubusercontent.com/amodevinc/healthbridge/main/docs/trace-mobile.svg">
    <img src="docs/trace.svg" width="100%" alt="Stored values after five deliveries. The exact copy leaves 12, 12, 18, 18, 18. With a note on delivery 04 the sequence is 12, 12, 18, 12, 12.">
  </picture>
</a>

**[Replay both outcomes](https://amodevinc.github.io/amodevinc/healthbridge/)** · [Inspect the worker](src/healthbridge/worker.py) · [Read the tests](tests/test_replay.py) · [Run the stack](#run-the-stack)

I built Healthbridge to trace a write from FastAPI through a Kafka queue to MongoDB. **All five requests return HTTP 202.** With an exact copy, only two change the record. The last request passes the API’s resource type check, then fails validation three times because it lacks `status`.

## Replay the deliveries

[Open the replay in your browser](https://amodevinc.github.io/amodevinc/healthbridge/). Start at delivery **04** and switch between **Exact copy** and **With a note**.

[Offline HTML](docs/replay.html) · The same example also works without a connection.

| What arrives after the correction | Worker decision | Stored value |
| --- | --- | ---: |
| The original payload again | Finds the receipt from delivery 01 and skips the write | **18** |
| The original plus `"note": [{"text": "Backfill"}]` | Saves a new receipt and updates the same resource | **12** |

After a successful write, the worker saves a receipt for the [resource payload](src/healthbridge/ingestion/events.py). The [database](src/healthbridge/services/repository.py) identifies a record by resource type and ID. Reordering JSON keys leaves the receipt unchanged. Adding a note changes it. Neither key tells the worker which version is newer.

That distinction matters for backfills. A source that can send older revisions needs a version ordering rule. An intentional return to a previously seen payload would also be skipped. The receipt check, record write and receipt insert are separate operations, so concurrent deliveries and crash recovery need separate tests.

### Reproduce the two runs

With Python 3.12 and `uv`, run these commands from the repository root.

```bash
uv sync --all-groups --frozen
uv run python -m examples.replay --check
```

The [capture script](examples/replay.py) posts each request to the FastAPI app, passes the serialized event to the worker and reads the result back through `GET /fhir/Observation/obs-014`. It starts each run with an empty database. The only input change is the note on delivery 04.

The capture uses the project’s validator and retry loop, an in-memory publisher and `mongomock-motor`. Authentication is disabled inside this test app. The check compares the figures and saved data with a fresh run without contacting Kafka, MongoDB or an identity provider. Use `--write` to regenerate the figures and refresh the saved requests after changing the example.

## Follow a write

| Entry point | Behavior |
| --- | --- |
| [`POST /ingest/fhir`](src/healthbridge/api/ingestion.py) | Checks the resource type and hands the event to the publisher. The response contains an event ID. |
| [`POST /fhir/{type}`](src/healthbridge/api/routes.py) | Validates and writes directly. A missing required field returns HTTP 422 here. |
| [`GET /fhir/{type}/{id}`](src/healthbridge/api/routes.py) | Reads the stored resource. Search with `GET /fhir/Observation?patient={id}` and pass `next_cursor` as `cursor` for another page. |
| [`DELETE /fhir/{type}/{id}`](src/healthbridge/api/routes.py) | Removes the stored resource. |

With Kafka enabled, the [publisher](src/healthbridge/ingestion/kafka.py) sends to `ingest.fhir.raw`. The worker waits 250 ms and then 500 ms between attempts. After a third failure it publishes to `ingest.fhir.dlq` before committing the consumer offset. A failed dead-letter send propagates to the consumer. Running the API alone with the default `KAFKA_ENABLED=false` uses a no-op publisher, so a 202 in that mode does not queue work.

[Validation](src/healthbridge/models.py) covers `Patient`, `Observation`, `Immunization` and `DocumentReference`. The locked `fhir.resources` 7.1.0 package uses its default FHIR 5.0.0 models. The HAPI adapter reads from an R4 test endpoint. The example makes no claim of R4 conformance.

## Run the stack

**Synthetic data only.** Keep patient data and production credentials out of this project.

```bash
docker compose up --build api worker
```

Compose enables Kafka delivery through Redpanda and starts the supporting services. Open the [API docs](http://localhost:8002/docs), [health check](http://localhost:8002/healthz), [metrics](http://localhost:8002/metrics) or [local Keycloak](http://localhost:8081). The development realm is for local use only.

[Authentication](src/healthbridge/services/auth.py) is on by default. The API uses OIDC discovery and cached JWKS to validate signed access tokens, checks issuer and audience, then enforces SMART-style scopes. Reads require `patient/*.read` and writes require `patient/*.*`.

<details>
<summary>Adapters, tracing and local development</summary>

- [`POST /ingest/hapi/patient/{id}`](src/healthbridge/ingestion/hapi.py) requests a synthetic patient’s `$everything` bundle from the public HAPI test server.
- [`POST /ingest/smart-card`](src/healthbridge/ingestion/smart_card.py) decodes a QR image, verifies the signed card against the issuer’s keys and extracts the bundle. Use publicly licensed test cards only. Native QR decoding needs ZBar (`brew install zbar` on macOS or `apt-get install libzbar0` on Debian or Ubuntu).
- Trace context travels in Kafka headers. The Grafana dashboard tracks ingestion and validation failures. To include the local observability and mail services, run the following command.

```bash
docker compose up --build api worker otel-collector prometheus grafana mailhog
```

The [secret providers](src/healthbridge/services/secrets.py) support environment variables and AWS Secrets Manager. The tests use Moto and require no cloud account.

</details>

## Checks

```bash
uv run ruff check .
uv run pytest
```

The [replay tests](tests/test_replay.py) cover both late deliveries, the malformed request, recovery from a temporary failure and a failed dead-letter send. They also compare a fresh capture with both README figures and the data embedded in the offline replay.
