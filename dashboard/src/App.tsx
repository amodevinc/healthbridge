import { useCallback, useEffect, useMemo, useState } from "react";

type ReplayAction = "seed" | "email";

type Summary = {
  resource_counts: Record<string, number>;
  processed_mail: number;
  demo_controls_enabled: boolean;
  recent_ingests: Array<{
    resource_type: string;
    source: string;
    ingested_at: string;
  }>;
};

type SystemNode = {
  id: string;
  label: string;
  technology: string;
  summary: string;
  boundary: string;
};

type FlowSegment = {
  id: string;
  d: string;
};

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL || "http://localhost:8002";
const demoControlKey = import.meta.env.VITE_DEMO_CONTROL_KEY || "";
const refreshIntervalMs = 15_000;

const systemNodes: SystemNode[] = [
  {
    id: "api",
    label: "FHIR API",
    technology: "FastAPI · FHIR R4",
    summary: "Accepts FHIR, HAPI, and SMART Health Card ingestion requests.",
    boundary: "OIDC/JWT scopes protect FHIR reads and writes; only synthetic data belongs here.",
  },
  {
    id: "keycloak",
    label: "Identity",
    technology: "Keycloak · OIDC",
    summary: "Publishes discovery metadata and rotating JWKS signing keys.",
    boundary: "The API verifies issuer, audience, expiry, and SMART-style resource scopes.",
  },
  {
    id: "redpanda",
    label: "Event queue",
    technology: "Redpanda · Kafka API",
    summary: "Separates ingestion from normalization with durable raw and dead-letter topics.",
    boundary: "At-least-once delivery is made safe by worker-side payload deduplication.",
  },
  {
    id: "worker",
    label: "Normalizer",
    technology: "Async Python worker",
    summary: "Validates, retries, deduplicates, and persists each queued FHIR event.",
    boundary: "Poison events are retried three times before the dead-letter topic receives them.",
  },
  {
    id: "mongo",
    label: "FHIR store",
    technology: "MongoDB · Beanie",
    summary: "Stores validated typed resources plus indexed retrieval metadata.",
    boundary: "Dashboard access exposes aggregate operational metadata, never resource contents.",
  },
  {
    id: "mailhog",
    label: "SMTP inbox",
    technology: "MailHog",
    summary: "Captures the fixed synthetic email used in the connector demo.",
    boundary: "It is a local-only sink; no production mail credentials are configured.",
  },
  {
    id: "mail-connector",
    label: "Document adapter",
    technology: "MailHog polling connector",
    summary: "Transforms a synthetic attachment into a FHIR DocumentReference event.",
    boundary: "Message IDs make polling restart-safe and every attachment follows the normal queue path.",
  },
  {
    id: "mcp",
    label: "Agent interface",
    technology: "healthbridge-mcp",
    summary: "Lets an LLM search synthetic patients, inspect timelines, and queue synthetic documents.",
    boundary: "The stdio server is local-only and rejects document writes without explicit synthetic acknowledgement.",
  },
  {
    id: "telemetry",
    label: "Telemetry",
    technology: "OpenTelemetry · Prometheus",
    summary: "Captures API and worker signals for metrics, tracing, and Grafana inspection.",
    boundary: "Tracing context propagates through Kafka headers instead of exposing resource data in the cockpit.",
  },
];

const flowSegments: FlowSegment[] = [
  { id: "keycloak-api", d: "M220 102 L248 184" },
  { id: "api-queue", d: "M282 230 L410 230" },
  { id: "queue-worker", d: "M548 230 L650 230" },
  { id: "worker-mongo", d: "M785 230 L852 230" },
  { id: "mailhog-connector", d: "M180 392 L262 392" },
  { id: "connector-queue", d: "M390 392 L458 278" },
  { id: "mcp-queue", d: "M670 102 L525 183" },
  { id: "mcp-mongo", d: "M728 102 L900 183" },
  { id: "api-telemetry", d: "M272 184 L818 102" },
  { id: "worker-telemetry", d: "M722 184 L840 102" },
];

function displayTime(timestamp: string) {
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date(timestamp));
}

function sourceLabel(source: string) {
  const labels: Record<string, string> = {
    api: "FHIR API",
    hapi: "HAPI FHIR",
    "smart-health-card": "SMART Health Card",
    smtp: "SMTP attachment",
    mcp: "MCP tool",
    "demo-seed": "Synthetic seed",
    "demo-replay": "Synthetic replay",
  };
  return labels[source] || source;
}

function flowLabel(source: string) {
  if (source === "smtp") {
    return "MailHog → document adapter → queue → normalizer → store";
  }
  if (source === "mcp") {
    return "MCP → queue → normalizer → store";
  }
  if (source === "demo-seed" || source === "demo-replay") {
    return `${sourceLabel(source)} → queue → normalizer → store`;
  }
  return `${sourceLabel(source)} → API → queue → normalizer → store`;
}

function activeSystemIds(source: string | undefined) {
  const common = ["redpanda", "worker", "mongo"];
  if (source === "smtp") {
    return ["mailhog", "mail-connector", ...common];
  }
  if (source === "mcp") {
    return ["mcp", ...common];
  }
  if (source === "demo-seed" || source === "demo-replay") {
    return common;
  }
  return ["api", ...common];
}

function activeFlowIds(source: string | undefined) {
  const common = ["queue-worker", "worker-mongo"];
  if (source === "smtp") {
    return ["mailhog-connector", "connector-queue", ...common];
  }
  if (source === "mcp") {
    return ["mcp-queue", ...common];
  }
  if (source === "demo-seed" || source === "demo-replay") {
    return common;
  }
  return ["api-queue", ...common];
}

function sleep(milliseconds: number) {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}

export function App() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState("api");
  const [replaying, setReplaying] = useState<ReplayAction | null>(null);
  const [replayNotice, setReplayNotice] = useState<string | null>(null);

  const loadSummary = useCallback(async (showLoading = false): Promise<Summary | null> => {
    if (showLoading) {
      setLoading(true);
    }
    try {
      const response = await fetch(`${apiBaseUrl}/status/summary`, {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        throw new Error(`Status request failed (${response.status})`);
      }
      const nextSummary = (await response.json()) as Summary;
      setSummary(nextSummary);
      setLastUpdated(new Date());
      setError(null);
      return nextSummary;
    } catch {
      setError("The pipeline status endpoint is unavailable. Check the API service and retry.");
      return null;
    } finally {
      if (showLoading) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadSummary(true);
    const timer = window.setInterval(() => void loadSummary(), refreshIntervalMs);
    return () => window.clearInterval(timer);
  }, [loadSummary]);

  const totalResources = Object.values(summary?.resource_counts ?? {}).reduce(
    (total, count) => total + count,
    0,
  );
  const latestEvent = summary?.recent_ingests[0];
  const selectedNode = systemNodes.find((node) => node.id === selectedNodeId) ?? systemNodes[0];
  const activeNodes = useMemo(
    () => new Set(activeSystemIds(latestEvent?.source)),
    [latestEvent?.source],
  );
  const activeFlows = useMemo(
    () => new Set(activeFlowIds(latestEvent?.source)),
    [latestEvent?.source],
  );

  const replayDemo = async (action: ReplayAction) => {
    if (!summary?.demo_controls_enabled || !demoControlKey) {
      setReplayNotice("Local replay controls are unavailable in this dashboard build.");
      return;
    }
    setReplaying(action);
    setReplayNotice(null);
    try {
      const previousActivity = latestEvent?.ingested_at;
      const response = await fetch(`${apiBaseUrl}/demo/replay/${action}`, {
        method: "POST",
        headers: { "X-Healthbridge-Demo-Key": demoControlKey },
      });
      if (!response.ok) {
        throw new Error(`Replay request failed (${response.status})`);
      }
      const result = (await response.json()) as { accepted: number; source: string };
      for (let attempt = 0; attempt < 5; attempt += 1) {
        await sleep(1_000);
        const refreshed = await loadSummary();
        if (
          refreshed?.recent_ingests.some(
            (event) => event.source === result.source && event.ingested_at !== previousActivity,
          )
        ) {
          break;
        }
      }
      setReplayNotice(
        `${result.accepted} fixed synthetic ${result.source} event${result.accepted === 1 ? "" : "s"} queued.`,
      );
    } catch {
      setReplayNotice("Replay failed. Confirm the local API, broker, and MailHog services are running.");
    } finally {
      setReplaying(null);
    }
  };

  return (
    <main>
      <header className="masthead">
        <div>
          <p className="eyebrow">Healthbridge · synthetic FHIR R4 demonstration</p>
          <h1>Pipeline cockpit</h1>
          <p className="description">
            A visual walkthrough of the real ingestion path. This display contains operational
            metadata only—never patient references, FHIR IDs, or resource bodies.
          </p>
        </div>
        <div className="health" aria-live="polite">
          <span className={`health-dot${error ? " is-down" : ""}`} />
          {error ? "Needs attention" : loading ? "Connecting" : "Pipeline online"}
        </div>
      </header>

      {error ? (
        <section className="error-panel" role="alert">
          <p>{error}</p>
          <button onClick={() => void loadSummary(true)} type="button">
            Retry status check
          </button>
        </section>
      ) : (
        <>
          <section className="summary-grid" aria-label="Pipeline totals">
            <article className="total-card">
              <p>Normalized resources</p>
              <strong>{loading && !summary ? "…" : totalResources}</strong>
            </article>
            <article className="total-card">
              <p>SMTP messages processed</p>
              <strong>{loading && !summary ? "…" : (summary?.processed_mail ?? 0)}</strong>
            </article>
            <article className="total-card">
              <p>Recent pipeline events</p>
              <strong>{loading && !summary ? "…" : (summary?.recent_ingests.length ?? 0)}</strong>
            </article>
            <article className="total-card total-card--activity">
              <p>Last activity</p>
              <strong>{latestEvent ? displayTime(latestEvent.ingested_at) : "Waiting"}</strong>
            </article>
          </section>

          <section className="cockpit-panel" aria-labelledby="system-map-title">
            <div className="section-heading">
              <div>
                <p className="eyebrow">Click a component to inspect its boundary</p>
                <h2 id="system-map-title">Live system map</h2>
              </div>
              <p className="flow-status" aria-live="polite">
                {latestEvent ? flowLabel(latestEvent.source) : "Awaiting a synthetic ingestion event"}
              </p>
            </div>
            <div className="map-scroll">
              <div className="system-map" data-active-source={latestEvent?.source || "idle"}>
                <svg className="flow-lines" viewBox="0 0 1000 470" aria-hidden="true">
                  <defs>
                    <marker
                      id="arrowhead"
                      markerHeight="7"
                      markerWidth="7"
                      orient="auto"
                      refX="6"
                      refY="3.5"
                    >
                      <path d="M0,0 L7,3.5 L0,7 Z" />
                    </marker>
                  </defs>
                  {flowSegments.map((segment) => (
                    <path
                      className={`flow-line${activeFlows.has(segment.id) ? " is-active" : ""}`}
                      data-flow={segment.id}
                      d={segment.d}
                      key={segment.id}
                      markerEnd="url(#arrowhead)"
                    />
                  ))}
                </svg>
                {systemNodes.map((node) => (
                  <button
                    aria-controls="component-detail"
                    aria-pressed={selectedNode.id === node.id}
                    className={`map-node map-node--${node.id}${
                      activeNodes.has(node.id) ? " is-active" : ""
                    }`}
                    key={node.id}
                    onClick={() => setSelectedNodeId(node.id)}
                    type="button"
                  >
                    <span>{node.label}</span>
                    <small>{node.technology}</small>
                  </button>
                ))}
              </div>
            </div>
            <aside className="component-detail" id="component-detail">
              <div>
                <p className="eyebrow">{selectedNode.technology}</p>
                <h3>{selectedNode.label}</h3>
              </div>
              <p>{selectedNode.summary}</p>
              <p className="boundary-note">{selectedNode.boundary}</p>
            </aside>
          </section>

          <div className="cockpit-columns">
            <section className="content-panel" aria-labelledby="recent-ingests-title">
              <div className="section-heading">
                <div>
                  <p className="eyebrow">Safe activity metadata</p>
                  <h2 id="recent-ingests-title">Recent pipeline events</h2>
                </div>
                <button className="quiet-button" onClick={() => void loadSummary()} type="button">
                  Refresh
                </button>
              </div>
              {summary?.recent_ingests.length ? (
                <div className="event-list">
                  {summary.recent_ingests.map((event, index) => (
                    <div className="event-row" key={`${event.ingested_at}-${index}`}>
                      <span className="source-chip">{sourceLabel(event.source)}</span>
                      <span className="event-flow">{flowLabel(event.source)}</span>
                      <time dateTime={event.ingested_at}>{displayTime(event.ingested_at)}</time>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="empty-state">No resources have reached the normalizer yet.</p>
              )}
              <p className="timestamp">
                {lastUpdated ? `Dashboard refreshed ${displayTime(lastUpdated.toISOString())}` : "Loading…"}
              </p>
            </section>

            <section className="content-panel resource-panel" aria-labelledby="resource-counts-title">
              <div className="section-heading">
                <div>
                  <p className="eyebrow">Stored by type</p>
                  <h2 id="resource-counts-title">Normalized resources</h2>
                </div>
              </div>
              <div className="resource-grid">
                {Object.entries(summary?.resource_counts ?? {}).map(([resourceType, count]) => (
                  <div className="resource-row" key={resourceType}>
                    <span>{resourceType}</span>
                    <strong>{count}</strong>
                  </div>
                ))}
              </div>
            </section>
          </div>

          {summary?.demo_controls_enabled ? (
            <section className="replay-panel" aria-labelledby="replay-title">
              <div>
                <p className="eyebrow">Local-only, fixed synthetic fixtures</p>
                <h2 id="replay-title">Replay the demo</h2>
                <p>
                  These controls send no caller-provided data. They reuse the exact seed and SMTP
                  fixtures exercised by the Compose demo.
                </p>
              </div>
              <div className="replay-actions">
                <button
                  disabled={replaying !== null || !demoControlKey}
                  onClick={() => void replayDemo("seed")}
                  type="button"
                >
                  {replaying === "seed" ? "Queueing FHIR seed…" : "Replay FHIR seed"}
                </button>
                <button
                  className="quiet-button"
                  disabled={replaying !== null || !demoControlKey}
                  onClick={() => void replayDemo("email")}
                  type="button"
                >
                  {replaying === "email" ? "Sending synthetic email…" : "Send synthetic email"}
                </button>
              </div>
              {replayNotice ? <p className="replay-notice" role="status">{replayNotice}</p> : null}
            </section>
          ) : null}
        </>
      )}
    </main>
  );
}
