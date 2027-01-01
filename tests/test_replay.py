from unittest.mock import AsyncMock, call, patch

import pytest

from examples.replay import DOCS, Recorder, artifacts, compare, deliveries
from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.models import FhirValidationError, normalize_resource
from healthbridge.worker import DeliveryResult, handle_delivery


@pytest.fixture(scope="module")
async def runs():
    return await compare()


def test_exact_copy_keeps_correction_even_after_key_reordering(runs):
    rows = runs["exact"]
    assert all(r["records"] == 1 and r["http"] == 202 for r in rows)
    assert [r["outcome"] for r in rows] == [
        "stored",
        "duplicate",
        "stored",
        "duplicate",
        "dead-letter",
    ]
    assert [r["receipts"] for r in rows] == [1, 1, 2, 2, 2]
    assert [r["stored"]["valueInteger"] for r in rows] == [12, 12, 18, 18, 18]
    assert list(rows[0]["incoming"]) != list(rows[1]["incoming"])
    assert rows[0]["digest"] == rows[1]["digest"] == rows[3]["digest"]
    assert rows[2]["digest"] != rows[3]["digest"]
    assert rows[2]["stored"] == rows[3]["stored"]


def test_only_the_note_changes_and_the_old_value_returns(runs):
    exact, noted = runs["exact"], runs["noted"]
    assert exact[:3] == noted[:3]
    assert noted[3]["incoming"] == exact[3]["incoming"] | {"note": [{"text": "Backfill"}]}
    assert noted[3]["digest"] != exact[3]["digest"]
    assert noted[3]["outcome"] == "stored"
    assert noted[3]["receipts"] == 3
    assert noted[3]["records"] == 1
    assert noted[3]["stored"]["valueInteger"] == 12
    assert noted[4]["incoming"] == exact[4]["incoming"]


def test_missing_status_exhausts_retries_and_preserves_each_record(runs):
    for rows in runs.values():
        assert [row["dead_letters"] for row in rows] == [0, 0, 0, 0, 1]
        assert [row["attempts"] for row in rows] == [1, 1, 1, 1, 3]
        last = rows[-1]
        assert last["http"] == 202
        with pytest.raises(FhirValidationError, match="status"):
            normalize_resource(last["incoming"])
        assert last["outcome"] == "dead-letter"
        assert last["stored"] == rows[-2]["stored"]
        assert last["receipts"] == rows[-2]["receipts"]


def test_figures_and_offline_replay_match_the_captured_requests(runs):
    for name, content in artifacts(runs).items():
        assert (DOCS / name).read_text(encoding="utf-8") == content, name


async def test_transient_failure_recovers_before_dead_letter():
    bus = Recorder()
    event = RawFhirEvent(resource=deliveries()[0][1], source="test")
    with (
        patch("healthbridge.worker.process_event", side_effect=[ConnectionError(), True]) as run,
        patch("healthbridge.worker.asyncio.sleep") as sleep,
    ):
        assert await handle_delivery(event, bus) == DeliveryResult("stored", 2)
    assert run.await_args_list == [call(event), call(event)]
    sleep.assert_awaited_once_with(0.25)
    assert bus.dead_letters == []


async def test_failed_dead_letter_send_propagates_to_consumer():
    bus = Recorder()
    bus.publish_dead_letter = AsyncMock(side_effect=ConnectionError("send failed"))
    event = RawFhirEvent(resource=deliveries()[-1][1], source="test")
    with (
        patch("healthbridge.worker.process_event", side_effect=ValueError("invalid")) as run,
        patch("healthbridge.worker.asyncio.sleep") as sleep,
        pytest.raises(ConnectionError, match="send failed"),
    ):
        await handle_delivery(event, bus)
    assert run.await_count == 3
    assert sleep.await_args_list == [call(0.25), call(0.5)]
    bus.publish_dead_letter.assert_awaited_once_with(event, "invalid")
