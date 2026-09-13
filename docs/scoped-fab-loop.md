# First product loop: explain one recent Fab job

Status: candidate exercised against current receipts, 2026-09-13.
No production store was changed or package published.

The operator needs a quick explanation of a chosen job without a fleet scan.
A single job directory previously discovered no sources. The Fab adapter now
accepts that directory and reads only its receipts or supported legacy attempt
output. State-root and explicit-file discovery retain their existing behavior.

```sh
milton scan fab --source fab=/path/to/fab/jobs/JOB \
  --store /path/to/new-derived-store.sqlite --format json
milton activity fab.job=JOB --store /path/to/new-derived-store.sqlite --format json
milton cost --per-outcome --store /path/to/new-derived-store.sqlite --format json
```

Use a new store to make the source scope explicit. A report over a reused store
can contain earlier ingested populations. The command does not automatically
fetch native harness billing, George outcomes or a global Somm ledger.

## Observation and correction

The first real job exercised had nine receipt files, which produced twelve
events, three identity joins and seven relations in under a second including
CLI startup. No sources failed. It exposed six non-counting cost rollups and no
selected billable cost observation. Zero selected dollars does not establish
free execution; actual cost is unavailable in this bounded source population.

It also exposed a semantic defect: the successful job's `needs_review` delivery
receipt was classified as failed. The candidate maps `needs_review` and
`uncertain` to unknown and retains `native_status`. Failed remains failed;
done remains succeeded. The corrected live exercise shows successful execution
and unresolved delivery, without claiming acceptance or a product outcome.

## Compatibility and promotion

This is a normalization correction. Existing events and source coordinates are
immutable. Do not use `--force` to overwrite them. Rebuild a fresh derived store
from the same retained source manifest, compare coverage, then switch consumers
only after that comparison. Keep the prior store for rollback. Preserve finding
ledgers and action receipts independently; they are not disposable indexes.
This candidate does not automate a fleet-store migration.

The next decision is whether exact native-harness accounting coordinates for
this job are available. Inspect those coordinates before scanning more history
or treating an unallocated cost as model quality evidence. Repeated use across
other jobs is still needed before calling this a reliable operating report.

Validation: 127 tests passed, two sibling-integration tests skipped in the
isolated checkout; strict typing, formatting, lint, package build and clean-wheel
release smoke passed. Synthetic wheel evidence proves the package contract, not
live cost coverage. New tests cover scope confinement, whole-root parity and
pending-versus-failed delivery semantics.

## Follow-up: exact native usage trace

The same pilot job was traced successfully on 2026-09-13. The initial trace required explicit attempt stdout files because finished-receipt
discovery suppressed them despite missing native session coordinates. The next
loop corrected discovery: the job directory now includes supported stdout when
a valid matching receipt lacks a usable native coordinate. Explicit files remain
supported for diagnosis. The adapter reads structured session IDs; do not extract
IDs from arbitrary tool-output text.

```sh
milton ingest fab --source fab=/path/to/jobs/JOB \
  --store /path/to/new-native-store.sqlite --format json
milton ingest opencode --since START_UTC --until END_UTC \
  --store /path/to/new-native-store.sqlite --format json
milton activity fab.job=JOB --store /path/to/new-native-store.sqlite --format json
milton cost --per-outcome --store /path/to/new-native-store.sqlite --format json
```

Choose the actual attempt files and UTC bounds for the job. The time window
bounds acquisition; attribution still requires exact source relationships.
This pilot yielded seven native usage observations, all attributed by exact
directed paths, with six non-counting Fab rollups excluded. Three stdout banner
lines generated visible malformed-record warnings. Native monetary values were
zero with unknown economic kind and accuracy: neither actual free execution nor
subscription inclusion is established. Delivery remains pending/unknown.

This resolves the native-coordinate question above for one job. Repeated jobs,
provider billing evidence and authoritative acceptance still remain before using
these reports to optimize cost per accepted change.

Automatic discovery was replayed against the original manual trace in a fresh
store. All seven selected attribution paths, accounting classifications and
outcomes match. Nonselected candidate search paths differ with ingestion order;
whole JSON byte equality is not claimed. The follow-up passed 129 tests with
two sibling integration skips, lint and strict typing. Malformed or mismatched
finished receipts cannot suppress native identity discovery; a valid native
coordinate still avoids redundant transcript reads. No producer receipt or
existing normalized event was rewritten.
