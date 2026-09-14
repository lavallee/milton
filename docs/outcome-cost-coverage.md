# Outcome inventory and cost coverage

`milton cost --per-outcome` includes `outcome_inventory`: latest known typed
outcomes even when no monetary observation is attributed to them. Missing cost
is `selected_amount_usd: null` and `cost_coverage: no_attributed_observations`.
It is not zero, implementation failure, or proof that no work happened.

`outcomes` and `denominators` retain their existing monetary projection. Their
scope is explicitly outcomes with attributed cost observations; an uncosted job
does not dilute a cost-per-outcome ratio. Attributed observations are not
necessarily complete invoices. Amounts retain their economic-kind breakdown,
including unknown-kind zero observations. Neither a job's reported success nor
a Git commit proves operator acceptance, adoption, integration or product value.

The inventory uses latest known outcomes in the supplied evidence. Existing
`--since`/`--until` arguments select cost events, not outcome dates. An empty cost
window can therefore still show known work. Outcome-type filters apply to both
views. Inventory coverage is limited to ingested typed outcome receipts; it is
not an assertion that the whole factory has been observed.

Trigger: completed Harbor Fab job `20260914T002745_5a2af4` ingested successfully
but was absent from the old cost table because no selected native monetary
observation was available. Its local candidate and unavailable independent
verification still matter to the operator. The contrasting OpenCode pilot
`20260913T151403_44e15d` has selected unknown-kind zeros; those do not establish
free work or make a defensible provider cost ranking.
