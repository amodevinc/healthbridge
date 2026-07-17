from httpx import AsyncClient


async def test_create_read_search_and_delete_fhir_resources(client: AsyncClient) -> None:
    patient = {
        "resourceType": "Patient",
        "id": "ada-lovelace",
        "identifier": [{"system": "https://example.test/mrn", "value": "MRN-001"}],
        "name": [{"family": "Lovelace", "given": ["Ada"]}],
        "gender": "female",
    }
    created = await client.post("/fhir/Patient", json=patient)
    assert created.status_code == 201
    assert created.json()["created"] is True

    observation = {
        "resourceType": "Observation",
        "id": "heart-rate-1",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]},
        "subject": {"reference": "Patient/ada-lovelace"},
        "valueQuantity": {"value": 72, "unit": "beats/minute"},
    }
    assert (await client.post("/fhir/Observation", json=observation)).status_code == 201

    fetched = await client.get("/fhir/Patient/ada-lovelace")
    assert fetched.status_code == 200
    assert fetched.json()["name"][0]["family"] == "Lovelace"

    search = await client.get("/fhir/Observation?patient=ada-lovelace")
    assert search.status_code == 200
    assert search.json()["entry"][0]["resource"]["id"] == "heart-rate-1"

    deleted = await client.delete("/fhir/Observation/heart-rate-1")
    assert deleted.status_code == 204
    assert (await client.get("/fhir/Observation/heart-rate-1")).status_code == 404


async def test_rejects_invalid_or_mismatched_fhir_payloads(client: AsyncClient) -> None:
    mismatch = await client.post(
        "/fhir/Patient", json={"resourceType": "Observation", "status": "final"}
    )
    assert mismatch.status_code == 422

    invalid = await client.post("/fhir/Observation", json={"resourceType": "Observation"})
    assert invalid.status_code == 422
