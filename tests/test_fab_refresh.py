import json
from pathlib import Path

import pytest

from milton.errors import ValidationError
from milton.fab_refresh import refresh_fab


def terminal(root: Path, job: str, status: str = "succeeded") -> Path:
    path = root / job / "receipts/job-outcome.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "schema": "fab.execution-receipt/v1", "kind": "job_outcome",
        "receipt_id": "receipt-" + job, "job_id": job,
        "occurred_at": "2026-09-14T00:00:00Z",
        "outcome": {"status": status},
    }))
    return path


def test_refresh_is_replay_safe_and_does_not_ingest_siblings(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    terminal(root, "selected")
    terminal(root, "sibling")
    first = refresh_fab(jobs_root=root, job_ids=["selected"], store_path=tmp_path / "events.db")
    second = refresh_fab(jobs_root=root, job_ids=["selected"], store_path=tmp_path / "events.db")
    assert len(first["selected_job_inventory"]) == 1
    assert first["selected_job_inventory"][0]["selected_amount_usd"] is None
    assert second["ingestion"]["adapters"][0]["events_inserted"] == 0
    assert second["ingestion"]["adapters"][0]["sources_unchanged"] == 1
    assert first["selected_job_inventory"] == second["selected_job_inventory"]


@pytest.mark.parametrize("invalid", ["running", "wrong-id", "../escape"])
def test_cohort_preflight_rejects_invalid_input_before_writing(tmp_path: Path, invalid: str) -> None:
    root = tmp_path / "jobs"
    terminal(root, "valid")
    if invalid == "running":
        terminal(root, invalid, "running")
    elif invalid == "wrong-id":
        path = terminal(root, invalid)
        data = json.loads(path.read_text())
        data["job_id"] = "elsewhere"
        path.write_text(json.dumps(data))
    store = tmp_path / "events.db"
    with pytest.raises(ValidationError):
        refresh_fab(jobs_root=root, job_ids=["valid", invalid], store_path=store)
    assert not store.exists()


def test_receipt_symlink_cannot_expand_cohort(tmp_path: Path) -> None:
    root = tmp_path / "jobs"
    path = terminal(root, "selected")
    other = tmp_path / "outside.json"
    path.rename(other)
    path.symlink_to(other)
    with pytest.raises(ValidationError, match="escapes"):
        refresh_fab(jobs_root=root, job_ids=["selected"], store_path=tmp_path / "events.db")
