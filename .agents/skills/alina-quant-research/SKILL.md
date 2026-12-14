---
name: alina-quant-research
description: Use for Alina SmartFlow Copy-Vault-only quantitative discovery, backtests, tuning, falsification, OOS/forward validation, and certification.
---

# Alina Quant Research — Copy-Vault Discovery V3.2

## Start / resume

Run first: `python tools/codex_research_context.py --auto`.
Treat its compact JSON as the default resume state. **Ne pas rescanner** Git complet, les 775 optimisations scellées, tout le dépôt ou de gros logs pour reconstruire le contexte. Si HEAD change, inspecter uniquement le delta pertinent depuis `base_sha`.
Inspect `process_memory_followup` on every resume. It reports eligible,
unbound, stale, and evidence-blocked Copy-Vault lessons; it never writes memory.

`HYPOTHESIS_LEDGER.jsonl` et `PROCESS_MEMORY.jsonl` sont append-only. Historical memory is guidance only, never certification.

## Core rule

One LLM controller; no LLM subagents inside an economic Discovery campaign. The PC does every deterministic calculation it can: Python, numpy/scipy, pytest, replay, backtest, bootstrap, permutations, Monte-Carlo, optimization, profiling and aggregation. CPU-first, local parallelism allowed. Model turns are scarce; CPU is not quota.

Preferred cadence: `1 model decision -> large local batch -> compact summary -> 1 model decision`.

## DISCOVERY — Copy-Vault only

Enter on a fresh family cycle, `needs-rediscovery`, PIVOT, or champion-challenger event. Read `references/discovery-v32.md` only then.

Default 12 structurally distinct hypotheses; hard minimum 8; target >=5 mechanism archetypes. `PARAMETER_ONLY` changes do not count as new hypotheses.

Only `copy_vault` is an executable economic family. Lead-Lag, Cross-Venue,
arbitrage, carry/funding and shadow/research-only families remain readable as
historical evidence, but must not be generated, tuned, replayed, certified or
promoted. The central machine scope in
`src/hl_observer/strategies/active_scope.py` is authoritative; environment
variables cannot widen it. Fail closed if a tool or stale status requests a
disabled family.

Before spending model turns enumerating combinations, use:
`python tools/codex_semantic_discovery.py --family copy_vault --pool-size 2000 --shortlist 12`.

The semantic engine expands locally, rejects invalid combinations, filters exact/near duplicates and high-confidence process-memory vetoes, applies bounded positive priors, scores research priority, and returns only a diverse shortlist. Search score is not economic proof.

Each realized hypothesis still needs mechanism, data surfaces, temporal operator, conditioning/regime, actionable future target, paper execution translation, rationale and falsification test. Register it in `hypothesis_ledger`.

## TOURNAMENT

Cheaply falsify first. Rank novelty, causal plausibility, available data, executable NET headroom, information gain and falsification cost. Accuracy/R2/IC alone never wins; prefer actionable markout distributions/quantiles, move probability/magnitude, hazard/time-to-move, fill/adverse-selection, or expected NET edge.

## EXPLOIT

Spend heavy local CPU only on survivors. Use `codex_quant_experiment.py` for one campaign or `codex_quant_batch.py` for many predefined campaigns. Batch without internal model round-trips; read `RESULT_SUMMARY.json` / `BATCH_SUMMARY.json` before detailed trials.

Escalate complexity only if simple baselines survive and each layer adds OOS economic value after costs.

## REDISCOVERY / challenger

After each material result record signatures, experiment IDs, `trial_count`, economic progress and one action: `IMPROVE`, `COMBINE`, `PIVOT`, `STOP`.

After appending a final ledger result, inspect `process_memory_followup` from
`python tools/codex_research_context.py --auto` or run
`python tools/codex_process_memory.py --ledger runtime/codex_research/HYPOTHESIS_LEDGER.jsonl --memory runtime/codex_research/PROCESS_MEMORY.jsonl status`.
The status command is read-only. Add a lesson only when it captures a reusable,
falsifiable Copy-Vault mechanism and the exact source row is eligible; do not
write a placeholder merely to make every cycle appear to learn.

When recording a measured result, preserve the exact day keys from
`statistics.observed_utc_day_starts_ms`; never reconstruct them from
`distinct_days`. These are observed UTC buckets, not proof that daily outcomes
are statistically independent. For `learn`, provide a JSON payload with
`source_record_id`, the exact `source_experiment_ids` and exact
`source_independent_utc_days` recorded in the ledger row, plus a
`process_memory` object containing the mechanism, context, motif, outcome,
confidence, and evidence text. Use `FAILURE` only for an actually rejected
result with experiment IDs and independent UTC days. Use `SUCCESS` only for
`PROMISING`/`PROVEN` `EXPLOIT` or `FREEZE` evidence. Use `BLOCKED` only for
`MORE_DATA`/`UNMEASURABLE` or `NO_GO_MORE_DATA`/`NO_GO_UNMEASURABLE` rows with
no experiment IDs, no independent days, and zero evidence count. The writer
derives the count from unique days,
binds a SHA-256 of the normalized source row, rejects duplicate or stale links,
and appends under the shared writer lock. `BLOCKED`, provisional, TRAIN-only,
and unmeasurable results never count as negative or positive economic evidence.
Process memory is advisory guidance, never a PnL receipt or certification.

Run `needs-rediscovery`: two comparable `PARAMETER_ONLY` retunes without positive progress, or two rejected/non-positive-headroom evaluations, force PIVOT.
Run `needs-challenger`: after 3 consecutive `IMPROVE` decisions without FREEZE, test >=4 orthogonal challengers before a fourth local improve.

High-confidence negative memory may veto only a sufficiently equivalent mechanism+context after repeated evidence. Retest is allowed with genuinely new data/surface, materially different causality, or contradictory fresh evidence. Positive memory is bounded and non-certifying.

## Scientific / safety contract

All tried variants count toward search pressure. Search/feedback evidence is disjoint from final held-out proof. OOS/forward observed then used to retune becomes exploratory; refreeze and collect new disjoint proof.

The economic objective is to maximize causal, reproducible NET PnL for the
canonical Copy-Vault strategy with 100 USD PAPER capital and x1 leverage. There
is no fixed daily dollar target, profit ceiling, or guaranteed positive result.
Never tune toward a display reference or force a positive verdict. A positive
TRAIN result alone is not proof. Use exact-HEAD gates, costs, liquidatability,
closed positions, provenance, no-lookahead and strict post-freeze forward.
`python tools/run_daily_economic_certification.py .` is the final authority.

Never route/sign/submit exchange orders, handle keys, deposits or withdrawals. Paper/read-only only; fail closed.
