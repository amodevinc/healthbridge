from prometheus_client import Counter, Histogram

resources_ingested_total = Counter(
    "healthbridge_resources_ingested_total",
    "FHIR resources successfully normalized and stored",
    ["resource_type", "source"],
)
validation_failures_total = Counter(
    "healthbridge_validation_failures_total",
    "FHIR resource validation failures",
    ["source"],
)
pipeline_latency_seconds = Histogram(
    "healthbridge_pipeline_latency_seconds",
    "Elapsed time from ingestion receipt to persistence",
    ["source"],
)
