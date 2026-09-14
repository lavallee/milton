# Refresh a completed-job cohort

Use the installed CLI to update a separate Milton projection from 1–25 explicitly
named terminal Fab jobs. This runs deterministic ingestion only; no provider
calls, approvals, task submissions, source writes or background service.

```sh
milton refresh-fab \
  --jobs-root /home/marc/.local/share/fab/jobs \
  --job-id 20260913T151403_44e15d \
  --job-id 20260914T002745_5a2af4 \
  --store /home/marc/.local/share/milton/factory-cohort.sqlite3 \
  > /home/marc/.local/state/milton/factory-cohort.json
```

Create the output directory before redirecting. The command validates all named
job-outcome receipts before writing the store: matching schema, kind, job ID and
terminal status. Running jobs and paths outside the selected roots are rejected.
It reads only selected job roots, not the global Fab ledger or sibling jobs.
Repeat the same command to ingest changed/late receipts; unchanged sources do
not insert duplicate events. Invalid cohorts fail before store creation; later
adapter failures can leave valid ingested records but return a nonzero exit and
explicit diagnostics, so do not treat that report as a complete refresh.

The JSON report binds the selected IDs, ingestion counters, missing outcome IDs,
and current per-job outcome/cost inventory. Missing monetary observations remain
null. Native costs require separately ingested native receipts; metadata-only
Fab ingestion does not scan native transcript stores. Existing exact relations
can connect previously ingested native observations to the selected jobs.
Terminal execution, independent verification, acceptance, integration and
customer value remain different evidence. A successful refresh proves receipt
coverage, not product success.
