"""Refresh an explicit bounded cohort of completed Fab jobs without model calls."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from milton.adapters.fab import FabAdapter
from milton.errors import ValidationError
from milton.ingest import Ingestor
from milton.model import utc_now
from milton.store import MiltonStore


def refresh_fab(*, jobs_root: Path, job_ids: list[str], store_path: Path) -> dict[str, Any]:
    selected = list(dict.fromkeys(job_ids))
    if not 1 <= len(selected) <= 25:
        raise ValidationError("select between 1 and 25 distinct completed jobs")
    root = jobs_root.expanduser().resolve()
    paths = []
    # Validate the entire cohort before creating or writing the projection store.
    for job_id in selected:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", job_id):
            raise ValidationError("invalid Fab job id")
        path = root / job_id
        if path.is_symlink() or path.resolve().parent != root:
            raise ValidationError(f"job root escapes the selected directory: {job_id}")
        receipt_path = path / "receipts/job-outcome.json"
        if not receipt_path.resolve().is_relative_to(path.resolve()):
            raise ValidationError(f"receipt source escapes the selected job: {job_id}")
        try:
            receipt = json.loads(receipt_path.read_text())
        except (OSError, ValueError) as error:
            raise ValidationError(f"completed job receipt unavailable: {job_id}") from error
        if not isinstance(receipt, dict):
            raise ValidationError(f"invalid completed job receipt: {job_id}")
        outcome = receipt.get("outcome")
        if (receipt.get("schema") != "fab.execution-receipt/v1"
                or receipt.get("kind") != "job_outcome"
                or receipt.get("job_id") != job_id
                or not isinstance(outcome, dict)
                or outcome.get("status") not in {"succeeded", "failed", "escalated", "cancelled"}):
            raise ValidationError(f"receipt does not establish a terminal job: {job_id}")
        if any(not source.resolve().is_relative_to(path.resolve())
               for source in FabAdapter().discover([path])):
            raise ValidationError(f"receipt source escapes the selected job: {job_id}")
        paths.append(path)
    if store_path.expanduser().resolve().is_relative_to(root):
        raise ValidationError("Milton projection store must be outside the Fab jobs directory")
    with MiltonStore(store_path) as store:
        summary = Ingestor(store).run([FabAdapter()], roots={"fab": paths})
        projection = store.outcome_attribution(outcome_types=["fab.job"]).to_dict()
    # JSON roundtrip gives an ordinary JSON document at this application boundary.
    document = json.loads(json.dumps(projection))
    inventory = [row for row in document["outcome_inventory"]
                 if row["reference"]["value"] in selected]
    return {
        "schema": "milton.fab-refresh/v1",
        "observed_at": utc_now().isoformat(),
        "selected_jobs": selected,
        "ingestion": summary.to_dict(),
        "failed": summary.failed or any(item.malformed_records for item in summary.adapters),
        "selected_job_inventory": inventory,
        "missing_outcome_jobs": sorted(set(selected) - {
            row["reference"]["value"] for row in inventory
        }),
        "limitations": [
            "Only explicitly selected job roots were ingested; no sibling jobs or global ledger.",
            "Native accounting requires separately ingested native receipts; Fab rollups are not invoices.",
            "Terminal execution does not establish acceptance or downstream product value.",
        ],
    }
