from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from healthbridge.config import get_settings
from healthbridge.services.mcp import HealthbridgeMcpService

service = HealthbridgeMcpService(get_settings())
mcp = FastMCP(
    "healthbridge-mcp",
    instructions=(
        "Query the Healthbridge synthetic FHIR pipeline. Never submit real PHI. "
        "The document ingestion tool requires an explicit synthetic=true acknowledgement."
    ),
)


@mcp.tool()
async def find_patient(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Find synthetic FHIR Patient resources by a name or identifier fragment."""

    return await service.find_patient(query=query, limit=limit)


@mcp.tool()
async def get_patient_timeline(patient_id: str, limit: int = 50) -> dict[str, Any]:
    """Read a synthetic patient's observations, immunizations, and documents."""

    return await service.get_patient_timeline(patient_id=patient_id, limit=limit)


@mcp.tool()
async def ingest_document(
    patient_id: str,
    title: str,
    content: str,
    document_type: str = "clinical-note",
    synthetic: bool = False,
) -> dict[str, str]:
    """Queue an explicitly synthetic plain-text document through the Kafka pipeline."""

    return await service.ingest_document(
        patient_id=patient_id,
        title=title,
        content=content,
        document_type=document_type,
        synthetic=synthetic,
    )


def main() -> None:
    """Run the local stdio MCP server."""

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
