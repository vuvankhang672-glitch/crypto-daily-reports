# Concept Research Protocol

Version: 0.2
Status: minimal operating workflow + credit-efficient early-exit gates
Authority: derived from `_registry/SCHEMA.md`, `_registry/AGENTS.md`, and `_registry/RULES.md`; early-exit workflow added 2026-08-27 (user decision after Round 2)

This protocol defines how an Agent researches one concept from a research question to an evidence-backed finding. It uses only the entities and fields defined in `SCHEMA.md`.

## 1. Research loop

```text
research question
  -> candidate selection
  -> narrow read
  -> observation
  -> interpretation
  -> evidence
  -> experiment
  -> finding
```

The loop is selective. The Agent must not read the complete corpus for one concept.

## 2. Step 1: research question

Create or identify one focused `research_question`.

The question must state:

```text
concept or artifact under study
what must be understood or tested
scope: symbols, timeframe, and date range when relevant
```

Good question:

```text
How do the selected Volume Profile artifacts calculate and use POC on BTCUSDT daily data?
```

Bad question:

```text
Find the best indicator in the corpus.
```

A question about effectiveness must be separated from a question about implementation.

## 3. Step 2: candidate selection

Before reading source, query the registry.

Select candidates using available classification and provenance fields:

```text
concept candidates, if already known
domain
artifact_type
language
Pine version
scope
basic tags
source_status
parse_status
similarity status
```

Select the smallest useful set. Record:

```text
candidate files/artifacts
selection criteria
excluded or unavailable candidates
registry query or selection method
```

If classification is missing, record that limitation and perform only the smallest justified discovery read. Do not silently scan the whole corpus.

## 4. Step 3: narrow read

Resolve every candidate through provenance:

```text
registry -> source_snapshot -> file -> relative_path
       -> verify content_hash when required -> read bounded source
```

Read only what answers the question, such as:

```text
relevant declarations
input definitions
calculation functions
state or data structures
signal conditions
plot/output sections
comments or documentation tied to the implementation
```

Do not modify, move, rename, reformat, or overwrite raw files. Do not copy the complete source body into the registry or a report.

Record the exact locator for each relevant excerpt: file, symbol, line, or bounded section.

## 5. Step 4: observation

Record only directly inspectable facts first.

An observation must include:

```text
observation
kind
value or exact source expression
locator
source_file_id
source_snapshot_id
relative_path
content_hash
method
created_at
agent_or_tool
status
```

Examples:

```text
Observation: volume is used in the profile calculation.
Observation: a POC value is selected from the largest volume bin.
Observation: request.security() is present.
Observation: strategy.entry() is called under condition X.
```

Do not add intent, quality, causality, profitability, or repaint claims to an observation.

## 6. Step 5: interpretation

After observations are recorded, create an interpretation that explains their likely meaning.

Every interpretation must:

```text
reference one or more observation records
state method
state limitations
include confidence only when useful
use candidate or requires_review status when unverified
```

Example:

```text
Observations:
  volume bins and a maximum-volume bin are present.

Interpretation:
  The artifact appears to implement a volume distribution and POC selection.

Status:
  requires_review
```

Keep these distinctions explicit:

```text
concept     != algorithm
feature     != signal
plot        != entry rule
scope       != repaint conclusion
```

An interpretation is not a fact and is not a validated finding.

## 7. Step 6: evidence

Attach evidence to each material interpretation or claim.

Evidence may be:

```text
source_observation
documentation
experiment_result
test
external_reference
```

Each evidence record must preserve:

```text
source_ref
locator
supports_claim, when applicable
strength
provenance
```

Use both supporting and contradicting evidence. If a claim cannot be traced to a source observation, test, or result, mark it `untraceable` or `unknown`.

## 8. Step 7: experiment

Run an experiment only when the question requires testing behavior or effectiveness.

Before execution, identify or define:

```text
hypothesis
dataset snapshot
protocol
symbols and timeframe
date range
entry and exit rules, if applicable
fees and slippage
position sizing
train/test or walk-forward method
purge/embargo requirements
deduplication rule
metrics
minimum sample size
```

The experiment record must preserve:

```text
experiment_id
hypothesis_id
protocol_id
dataset_id
code_revision
execution environment
status
```

The dataset and protocol must be fixed for the run. Record failed, negative, inconclusive, and invalidated experiments as well as successful ones.

A backtest result supports only the tested protocol and dataset. It does not automatically establish that a concept, algorithm, indicator, or signal is generally effective.

## 9. Step 8: finding

Create a `finding` only after the relevant evidence or experiment result is recorded.

A finding must contain:

```text
statement
knowledge_status
method
evidence_refs
limitations
created_at
reviewed_at, when reviewed
```

Use the appropriate status:

```text
draft
reviewed
supported
contradicted
inconclusive
retired
```

A finding may be supported and still limited in scope. State the tested symbols, timeframe, dataset, sample size, and known limitations.

Do not promote a finding to validated knowledge without reproducible evidence and review.

## 10. Provenance chain

The complete chain must remain recoverable:

```text
finding
  -> evidence
  -> result or observation
  -> artifact
  -> file
  -> source_snapshot
  -> repository
  -> original source
```

If the chain breaks, the result cannot be presented as verified knowledge.

## 11. Revision and contradiction

Research is append-only with respect to history.

When new evidence changes an interpretation or finding:

1. preserve the prior record;
2. create a new record or revision;
3. link the contradiction or superseding evidence;
4. explain what changed;
5. retain both records for auditability.

Never overwrite an earlier observation, experiment result, or finding.

## 12. Credit-efficient early-exit workflow (MANDATORY for effectiveness research)

Authority: user decision 2026-08-27. This section overrides the plain linear loop when the research question is about **improving a production feature** (e.g., reducing false positives). It exists because Round 1-2 showed every confirmation-style filter (momentum/regime/volume/participation) fails on this system's cycle-bottom feature, and robustness/OOS cannot rescue a mechanism that is structurally wrong.

### 12.1 The workflow

```text
DISCOVERY (narrow, targeted)
   |
   v
[GATE A] Candidate mechanism truly different from already-rejected families?
   |-- NO --> STOP (record: family exhausted)
   |
   v YES
Narrow-read source
   |
   v
[GATE B] Computable AS-OF at the fire date (no lookahead, no post-hoc confirmation)?
   |-- NO --> REJECT (record: confirmation-lag family)
   |
   v YES
Small experiment (baseline + candidate, harness must match baseline definition)
   |
   v
MFE/MAE attribution (fires removed vs kept, forward 30/60/90d)
   |
   v
[GATE C] Does it remove many good early-entries (MFE >= +10%)?
   |-- YES --> REJECT NGAY (record: precision<recall; do NOT run robustness/OOS)
   |
   v NO (candidate survives)
Robustness (param sensitivity)
   |
   v
Out-of-sample / temporal split
   |
   v
Verdict + finding
```

### 12.2 Hard rules

1. **GATE A — mechanism difference**: If the candidate belongs to a family already REJECTED for this feature (e.g., momentum confirmation, regime filter, volume/participation confirmation, MA cross), STOP or REJECT without running experiments. Do not re-test the same mechanism with different parameters. Known-rejected families are recorded in `research_history.md`.
2. **GATE B — as-of computability**: The candidate must be measurable at the fire date itself (decline quality, bottom structure, contraction, drawdown shape, risk-gate). If the concept only becomes favorable AFTER the price turns (any "confirmation" flavor), it fails this gate.
3. **GATE C — attribution before robustness**: MFE/MAE attribution is run immediately after the small experiment. If removed fires have high MFE (>= +10% for a large share), REJECT immediately. **Never spend credit on robustness/OOS for a candidate that fails GATE C** — parameter tuning cannot fix a structural recall loss.
4. **Narrow discovery only**: Do not launch broad discovery rounds. Only run targeted discovery for the families that satisfy GATE A/B (currently: decline-quality / bottom-structure / risk-gate at fire date). If targeted discovery finds no qualifying candidate, STOP and record that.
5. **Anti target-leakage**: LUNA and other historical false positives are VALIDATION cases, never optimization targets. A candidate is evaluated by mechanism and by MFE/MAE of removed fires, not by whether it happens to block one specific date.
6. **Record every gate result**: Even rejected-at-gate candidates get an observation/finding row (status REJECTED + reason + gate) so future agents do not repeat them.

### 12.3 Cost rule (credit)

Robustness + OOS together may cost more than the experiment itself. Under this workflow they are only run for candidates that survive all three gates. A candidate rejected at any gate is recorded with status REJECTED and the gate name in the finding, and no further work is spent on it.

## 12. Minimal research record

For each completed research loop, report:

```text
Question:
Candidate selection:
Files/artifacts read:
Observations:
Interpretations:
Evidence:
Hypothesis:
Dataset and protocol:
Experiment result:
Finding:
Limitations:
Status:
Next research question:
```

If no experiment was required, write `not run` and explain why.

## 13. Stop conditions

Stop and request human direction when:

```text
provenance is missing or ambiguous
raw source modification is requested
the candidate set cannot be justified
the question requires unavailable data
the experiment protocol is undefined
a requested conclusion exceeds the evidence
an access or license restriction is encountered
```

On stop, preserve existing records and report the exact blocker.

## 14. Explicit boundaries

This protocol does not define:

```text
SQL tables or indexes
scanner implementation
regex rules
Pine parser implementation
translator implementation
backtest implementation
production trading logic
```

It defines the order and evidence discipline for research. Those implementation decisions require separate approval and must remain consistent with `SCHEMA.md` and `AGENTS.md`.
