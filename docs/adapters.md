# Source adapters

Milton's built-ins are read-only and dependency-free. `milton scan` runs all
of them by default; `milton scan codex fab git` limits a pass. Every emitted
field declares recovered, inferred, unavailable, or redacted coverage, and a
source failure is recorded without stopping the other adapters.

A scan buffers up to 256 normalized records before taking the SQLite writer lock. Each batch commits together. If a row conflicts, the batch rolls back and Milton reapplies its valid prefix. The failed source stays eligible for retry, and other sources can continue.

The Fab and Barnowl adapters are format readers, not package integrations.
Milton imports or installs neither producer. Barnowl research outcomes are even
more narrowly bounded: the adapter has no default root and cannot discover a
private ledger unless the operator supplies an explicit source path.

| Adapter | Default source | Recovered surface |
| --- | --- | --- |
| `barnowl-research-outcome` | none; explicit `--source` required | metadata-only `barnowl.research-outcome/v1` outcomes, their exact attempt/correlation/domain coordinates, and receipt-owned Somm call relations |
| `claude-code` | `~/.claude/projects/**/*.jsonl` | sessions and subagents, turns, streamed model usage, paired tools |
| `chip` | `candidate-receipts*.jsonl` (override with `MILTON_CHIP_RECEIPTS`) | bounded candidate custody outcomes plus exact finding-revision origin and receipt verification relations |
| `codex` | `~/.codex/sessions/**/rollout-*.jsonl` | sessions, turns, tools, token usage, task completion |
| `fab` | `~/.local/share/fab/jobs/*/receipts/*.json`, with legacy ledger/stdout fallback | source custody, job/attempt outcomes, rollups, verifier/artifact receipts, and exact native coordinates |
| `george` | `$GEORGE_CENTRAL_DIR/.george/inbox` or a sibling `Central` checkout | work lifecycle outcomes, gate mint/consult/decision/disposition evidence, and George entry → Fab/Git/session joins |
| `git` | `$MILTON_PROJECTS_ROOT`, `$GEORGE_PROJECTS_ROOT`, or the detected projects root | commits across all refs, parents, repository identity |
| `hermes` | `~/.hermes/state.db` | sessions, turns, model/tool calls, actual or marked-estimated session cost |
| `native-memory` | current checkout; override with factory roots | metadata-only inventory of `AGENTS.md`, `CLAUDE.md`, `MEMORY.md`, rule files, and `SKILL.md`; optional versioned host access rows |
| `decision-memory` | current checkout; override with decision-store roots | metadata-only `decisions/*.md` inventory and optional versioned host access rows |
| `opencode` | `~/.local/share/opencode/opencode.db` | sessions, typed parts, model usage, tool calls and cost |
| `pi` | none; explicit `--source pi=PATH` required | Pi v3 session, assistant call status, and native usage observations |
| `somm` | `~/.somm/global.sqlite` | mediated production/gold/judge calls, cost/custody provenance, eval and campaign receipts, decisions, recommendations, late updates, and exact joins |
| `spindle` | `$MILTON_SPINDLE_RECEIPTS` or `$SPINDLE_HOME/receipts` | procedure evaluation and promotion receipts with exact Milton/Chip origin, baseline/variant tuple, and evaluated binding |

Every cost event distinguishes amount `basis` (`reported`, `computed`, or
`unknown`), economic `kind` (`marginal`, `notional`, `included`, or `unknown`),
and `accuracy` (`actual`, `estimated`, or `unknown`). “Reported” means the
upstream artifact supplied the amount; it does not by itself claim that a
provider invoice supplied it. See [accounting](accounting.md).

## Pi session accounting

To import a selected file or directory, run `milton ingest pi --source pi=PATH`.
Milton reads v3 JSONL session files and retains metadata even with `--content full`.
Each assistant call and usage entry uses its native session and entry IDs. Fab
attribution requires a producer relation naming that exact Pi session. The
response ID alone supplies no cross-provider accounting join.

Pi reports cached reads and writes separately. Reasoning tokens are a subset of
output. A monetary total explicitly flagged `totalFromProvider` is provider
reported, including a reported zero. A positive catalog total is an estimate.
An unflagged zero leaves the amount unknown. Usage for cache warming,
compaction and branch summaries is kept when present. Pending/deferred messages
do not supply completed calls. A fork can contain copies of its parent's entries;
the adapter imports its session metadata and issues a diagnostic. This can
undercount work unique to the fork.

See the upstream [Pi session format](https://github.com/earendil-works/pi/blob/05fd3fbda0bbb9a1c7a76e4bf92ab58ed77c8d94/packages/coding-agent/docs/session-format.md)
and [usage fields](https://github.com/earendil-works/pi/blob/05fd3fbda0bbb9a1c7a76e4bf92ab58ed77c8d94/packages/ai/src/types.ts#L467-L495).

## Current coverage limits

The table describes implemented recovery, not complete source custody. The
most important known limits are:

- Legacy Somm databases may lack the evidence/custody tables added through
  schema v22. The adapter reads their call ledger, records an explicit coverage
  diagnostic, and continues. Current databases expose first-class production,
  shadow-gold, and shadow-judge calls plus eval results/receipts, campaigns,
  decisions, recommendations, and late updates.
- Legacy Fab jobs may predate `fab.execution-receipt/v1`. Milton reads their
  ledger and supported native transcripts as a fallback and records missing
  session ids honestly. Current jobs expose deterministic attempt correlation,
  source/commission custody, terminal semantics, verifier and artifact ids,
  and non-counting rollups with named child accounting keys.
  Resumed attempts and revised delivery decisions retain distinct receipts.
  When a delivery decision exists, the current Fab job projection follows
  its latest delivery decision. Jobs with only harness evidence follow
  their latest terminal observation.
- George provides explicit entry links and lifecycle outcomes. It does not yet
  provide the finding intake/disposition receipt needed to derive Milton's
  `acted_on` state. Existing gate rows also provide no consultation-read
  receipt, so consultation remains unavailable rather than being interpreted
  as non-use.
- Chip exposes idempotent candidate custody receipts. Milton reads only that
  public receipt ledger, not Chip's candidate or fixture store. Spindle exposes
  bounded evaluation and promotion receipts only for procedure manifests that
  provide complete origin and tuple custody.
- Native file and decision stores usually expose inventory but no trustworthy
  load/retrieval/reference/application log. Milton reports every absent stage
  as unknown. A local `.milton-memory-access.jsonl` is consumed only when the
  host explicitly exports `milton.memory-access/v1` rows; retrieval never
  implies application.
- Barnowl's optional envelope deliberately contains no prompt/evidence bodies,
  tokens, latency, or cost. Milton rejects those keys recursively, even under
  `--content full`; Somm remains authoritative for call telemetry and monetary
  facts. A malformed line is diagnosed with its line number and cannot suppress
  valid neighboring lines.

These are producer-contract gaps, not invitations for Milton to reconstruct
facts heuristically. The proposed changes are scoped as commissions under
[`plans/milton-product/commissions`](../plans/milton-product/commissions/README.md).
Until those contracts land, reports must surface the missing coverage and keep
ambiguous work unassigned.

## Exact directed relations

Current relation emission is deliberately narrow:

- Barnowl emits one
  `somm.call --produced--> barnowl.research-outcome` relation for each exact,
  non-null call ID carried by the outcome receipt. Attempt, correlation, and
  domain-object records are retained only from endpoints present together in
  that same envelope. Timestamps, hashes, provider/model similarity, and row
  order never establish identity or a work relation.
- For legacy job-scoped correlation, Somm emits
  `fab.job --produced--> somm.call`. Current Fab attempts use the explicit
  `<job>:attempt:<n>` coordinate; the Somm row supplies the association and the
  Fab finished receipt owns the directed `fab.attempt --produced--> somm.call`
  assertion, avoiding two competing producers for one relation.
- Fab emits `george.entry --verifies--> fab.job`,
  `fab.attempt --attempt_of--> fab.job`, and exact `produced` relations to
  Somm calls, native harness sessions, commits, and review artifacts from its
  producer-owned receipts. Attempt correlation is `<job>:attempt:<n>`; stdout
  parsing is used only for legacy jobs without a finished receipt.
- Somm call rows link explicitly to workloads and eval results. Eval results
  and receipts `evaluate` their named calls; auxiliary calls and receipts are
  `part_of` their exact eval result. Campaign events are `part_of` campaigns;
  decisions and recommendations `act_on` their named workload; late updates
  `act_on` their named call. Shared eval `run_id` values remain crosswalks.
- George emits `george.entry --verifies--> fab.job` from an explicit
  `context.fab_job_id`. When the same receipt carries a Git SHA it also emits
  `fab.job --produced--> git.commit`; without a Fab coordinate, the George
  entry is the subject.
- George emits a distinct `gate-evidence` event for each explicit human gate,
  declared consultation, marked gate decision, or marked gate disposition.
  Exact `work_coordinate`/`triage_coordinate` values or one exact ref/edge
  target become a canonical `george.gate` coordinate. Each mint keeps its own
  `george.gate-mint` identity and links to the coordinate with `part_of`;
  consultation/decision events use `evaluates`, and dispositions use
  `acts_on`. Missing or conflicting coordinates abstain from emitting a
  relation.
- Chip receipts assert exact
  `milton.finding-revision --produced--> chip.candidate` origin and
  `chip.candidate-receipt --verifies--> chip.candidate` custody. Candidate
  capture is deliberately not modeled as evaluation or promotion.
- Spindle evaluation receipts `evaluate` both the exact Milton finding revision
  and Chip candidate. Promotion receipts `promote` both and `produce` the
  evaluated binding coordinate. Fab then relates the promotion/finding origin
  to its exact post-promotion job. Somm procedure outcome receipts `evaluate`
  the exact promotion and `verify` the named Fab job.
- Procedure-outcome eval receipts also `evaluate` both native Somm calls: the
  baseline is producer-owned `source_call_id`, and the promoted arm is
  producer-owned `call_id`. A free-form baseline label alone is rejected.

These relations use `source_receipt`, confidence 1, and exact event evidence.
They do not use timestamp proximity, token counts, content hashes, or stdout
equality. The same coordinates continue to emit crosswalks independently.

## Planned adapter expansion

Somm auxiliary/evaluation/action/procedure records, Fab verifier/artifact and
procedure-origin receipts, George dispositions, the idempotent Chip candidate
round trip, and Spindle evaluation/promotion receipts are implemented.
Additional relations remain separate from identity crosswalk edges.

## Privacy contract

The default `--content metadata` policy never stores transcript bodies, tool
inputs/outputs, George content/context, commit messages, author identities, or
Fab launch/tag bodies. Milton stores hashes and lengths where they are useful
for equality and recurrence analysis. Raw bodies require the explicit
`--content full` opt-in and remain local.

Identifiers needed to join systems—Fab job IDs, George entry IDs, Git SHAs,
native session IDs—are structural metadata and remain queryable. Adapter tests
assert both the redacted default and full-content opt-in.

## Incremental behavior

Milton fingerprints each source (including SQLite WAL state and Git refs) and
skips unchanged inputs. JSONL sources are append-safe. Calls that are still
open at EOF are not persisted under their final identity; a later pass recovers
them after the matching output appears. This keeps the normalized store
append-only while live Codex and Claude transcripts grow.

Use fixed ISO bounds for a strictly repeatable pass. `--until` is exclusive:

```console
milton scan --since 2026-07-10T00:00:00Z --until 2026-07-11T00:00:00Z
```

Both bounds enter the source fingerprint and adapter-run coverage. Duration
cutoffs such as `7d` intentionally move on every invocation. A
malformed native record is diagnosed and skipped. A source-level exception is
reported as a failed source and does not suppress other adapters.

## Overrides

Discovery can be replaced per adapter without a config file:

```console
milton scan git george \
  --source git=/srv/projects \
  --source george=/srv/Central/.george/inbox
```

Memory roots are explicit in a factory-wide audit:

```console
milton scan native-memory decision-memory \
  --source native-memory=/srv/factory/skills \
  --source decision-memory=/srv/project-a \
  --source decision-memory=/srv/project-b
milton memory audit --cutoff 2026-07-18T00:00:00Z
```

Multiple roots for one adapter may be supplied by repeating `--source`. The
machine-readable ingestion result and stored adapter-run coverage distinguish
`ok`, `empty`, and `error`, including adapters that legitimately emitted zero
events in the requested window.

## Explicit Barnowl outcome accounting

Scan a chosen private-safe envelope alongside the authoritative Somm database:

```console
uv run milton scan somm barnowl-research-outcome \
  --source somm=/explicit/path/global.sqlite \
  --source barnowl-research-outcome=/explicit/private/research-outcomes.jsonl \
  --force
```

Then select the new typed denominator without changing the existing outcome
precedence:

```console
uv run milton cost --per-outcome \
  --outcome-type barnowl.research-outcome \
  --store .milton/events.db --format json
```

The scan reads its explicitly named inputs and writes normalized records to the
Milton store. The cost projection is offline and read-only. Milton keeps only
the envelope's coordinate, treatment, authority, and judgment/error metadata.
It obtains tokens, latency, and cost from the separately selected Somm call
whose exact ID is named by the typed receipt relation. Attribution requires the
selected Somm cost's immediate call root and the receipt-authored, one-step,
forward `produced` edge to the outcome. Crosswalks, reverse edges, longer walks,
and cycles cannot substitute for that edge.

## Barnowl effectiveness projection

After the normalized store exists, run the specialized projection without
rescanning either source:

```console
uv run milton effectiveness barnowl \
  --store /explicit/private/milton.db \
  --since 2026-07-10T00:00:00Z \
  --until 2026-07-11T00:00:00Z \
  --join-coverage-threshold 0.95 \
  --format json
```

This command opens the existing SQLite store read-only. It does not discover or
scan Barnowl/Somm sources, append normalized events, contact a provider, or
control a route. Both bounds select receipt outcomes and monetary observations;
`--until` is exclusive and also serves as the reproducibility cutoff. Supporting
call events before `--since` may establish an exact selected-cost root, but a
Barnowl receipt outside the selected window cannot enter the denominator or a
follow-up chain. A predecessor before `--since` is reported as
`outside_window`; it is never followed silently.

The report keeps two denominators deliberately separate:

- receipt-coordinate coverage starts from receipt call slots. It reports null
  IDs, non-null occurrences, distinct and cross-receipt duplicate IDs, exact
  selected observations joined, and receipt call coordinates with no selected
  cost. Its exact-join percentage is joined non-null coordinate occurrences
  divided by all non-null coordinate occurrences;
- selected-window allocation starts from accounting-selected observations. It
  partitions every observation and Decimal amount exactly once into
  `attributed`, `ambiguous`, or `unallocated`, with observation/cost percentages
  and attribution reason counts.

A zero denominator is `null`, not zero-percent success. The default exact-join
threshold is `0.95` and accepts any value in `[0,1]`; meeting it removes only the
coverage gate. It does not by itself make effectiveness claimable.

Only the case-sensitive receipt judgments `ADMITTED`, `REJECTED`, and
`CORROBORATED` have standardized semantic meaning. `outcome.kind=error` supplies
the error bucket. Every other judgment—including `EVIDENCED`, `PARTIAL`,
`UNANSWERED`, and `verified`—stays an exact raw label in an `unmapped` bucket and
cannot be promoted into an admission or corroboration. Follow-up chains also
abstain on missing/out-of-window predecessors, cross-domain links, forks,
cycles, or non-increasing timestamps. See
[outcome attribution](outcome-attribution.md#barnowl-usage-versus-effectiveness)
for the complete claimability fence.

### Owner post-merge run

The owner performs one explicit run of the command above against the already
normalized private two-workload store, using fixed ISO bounds and the default
threshold. Record the schema version, window/cutoff, receipt-coordinate
coverage, selected-window conservation, semantic status, and closed reason
codes in George item `01KXVC2A40QMECJYQE50QWG9WA`. Do not copy event/call,
attempt/correlation, domain-object, prompt, provider/model, path, URL, source
path, or body data into George, and do not revise source-document live numbers
before that owner run.
