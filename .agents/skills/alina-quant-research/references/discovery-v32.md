# Discovery V3.2 — quota-first semantic control plane

V3.2 wraps the V3.1 scientific controller; it does not replace economic gates. Use this reference only during Discovery, Rediscovery or champion-challenger work.

## Context first

Run `python tools/codex_research_context.py --auto`. Do not reconstruct state by reading full Git history, the sealed 775 optimization list, all docs or raw trial logs. The local context pack should answer what family is underworked, what failed/succeeded, what is vetoed, how much search pressure accumulated, and what actions are admissible.

## Semantic expansion on CPU

Use `codex_semantic_discovery.py` to generate a broad **semantic** Cartesian pool over event × context × data surface × temporal operator × regime × target × execution. CPU may enumerate thousands of candidates without spending model turns.

The local engine should:
- reject declared invalid combinations;
- exact-dedupe and near-dedupe candidates against evaluated ledger semantics;
- apply process-memory **veto** only after repeated high-confidence failure for sufficiently equivalent mechanism+context;
- allow **retest** when documented new data/surface, materially different causality or fresh contradictory evidence satisfies the condition;
- use positive memory only as a bounded soft boost;
- rank novelty, under-covered surfaces, data feasibility, falsification efficiency and executable-headroom hints;
- return a small archetype-diverse shortlist.

The ranking is research scheduling only. It cannot certify PnL.

For a bounded local sample, pass `--tranche-reference` and `--tranche-root`
to the discovery CLI. The reference binds the selected tranche hashes. Add
`--replay-feasibility` to measure individual 120-second Copy-Vault episodes
at 0 and 250 ms for the matching leader-add, depth-aware plans. This is a
scheduling signal only. It does not establish SAFE admission, complete
portfolio coverage, or net profitability. The resume context checks the
reference and physical tranche hashes again. Reported sample counts are not
independently recomputed there. External samples without a repository-local
binding are not accepted by the resume context.

## Model realization

The LLM spends reasoning only on the shortlist: refine causal story, check identifiability, define falsification, choose cheap tournament tests, then dispatch local computation. Avoid a model turn between trials that can be predefined.

Default realized Discovery set: 12 hypotheses, minimum 8, >=5 archetypes. Cosmetic threshold/window/seed changes are `PARAMETER_ONLY`.

## Memory asymmetry

Negative high-confidence repeated evidence may stop rediscovery of the same failed region. Positive evidence never grants a pass: it only increases priority slightly. Any OOS/forward evidence used for adaptation loses held-out status.

## Economic invariants

The objective is to maximize causal, reproducible NET PnL for Copy-Vault with
100 USD PAPER capital and x1 leverage. There is no fixed daily dollar target,
profit ceiling, or guaranteed positive result. Copy-Vault is the only active
economic family. Venue, lead-lag, and funding mechanisms may only be contextual
features inside a valid Copy-Vault hypothesis; they must never create a separate
signal route, family, replay, or promotion (`DISABLED_BY_SCOPE`).

Full fees, spread, slippage, latency, capacity, fill/liquidatability, closed
positions, provenance, no-lookahead, frozen parameters, independent OOS and
strict post-freeze forward remain mandatory. Held-out OOS, forward, and
certification observations are evidence only: once observed, they must not be
used to tune the candidate. A retuned candidate requires a new freeze and new,
disjoint evidence.
