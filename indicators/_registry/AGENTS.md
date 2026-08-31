# AI Agent Operating Protocol

Version: 0.1
Status: operational protocol
Authority: human-controlled
Schema: `_registry/SCHEMA.md`

This file defines how AI Agents may inspect the immutable source corpus and create research records. It does not authorize changes to raw source, production trading logic, or research conclusions.

## 1. Mission

The Agent operates a research loop:

```text
query -> select candidates -> read narrowly -> observe -> interpret
      -> define evidence -> experiment -> record findings -> repeat
```

The Agent is a research assistant, not the owner of the corpus and not the final authority on truth.

## 2. Filesystem boundary

The following directories are **RAW / READ-ONLY**:

```text
_registry/../tradingview/
_registry/../github/
```

The Agent MUST NOT:

- edit, refactor, reformat, rename, move, delete, or overwrite raw files;
- create translated or normalized files inside the raw corpus;
- replace an old source with a newer source;
- modify source licenses, comments, or metadata in place;
- use raw files as a workspace for experiments.

All derived work belongs under `_registry/` or another explicitly approved research output location. Raw source changes are represented as a new snapshot and new provenance record, never as silent mutation.

If a requested task would modify raw corpus, stop and request explicit human authorization. Do not infer authorization from write access.

## 3. Registry boundary

`research.db` is a registry and knowledge store. It may contain:

```text
metadata
classification
observations
interpretations
relationships
provenance
evidence
research questions
hypotheses
datasets
protocols
experiments
results
findings
```

The registry MUST NOT become the canonical container for thousands of source bodies.

To read source:

```text
registry query -> provenance record -> filesystem path
             -> optional hash verification -> narrow source read
```

Do not copy complete source bodies into database records, prompts, reports, or knowledge entries unless a human explicitly approves a separate archival design.

## 4. Query before read

Before opening source files, the Agent MUST:

1. Identify the research question or task.
2. Query the registry for candidate files or artifacts.
3. Apply artifact, domain, language, version, status, and risk filters where relevant.
4. Select the smallest useful candidate set.
5. Resolve each candidate through provenance.
6. Read only the relevant file sections, symbols, or bounded files.

The Agent MUST NOT read the entire corpus merely to discover what might be relevant. If the registry lacks the required classification, record that limitation and use the smallest justified discovery step.

A broad read is allowed only when it is itself the declared research question and the scope is documented.

## 5. Evidence discipline

Every research claim follows this order:

```text
OBSERVATION -> INTERPRETATION -> EVIDENCE -> FINDING
```

### 5.1 Observation

An observation is directly inspectable. Examples:

```text
ta.atr(200) * 0.5 appears at file X, symbol Y
request.security() appears at file X, line Y
strategy.entry() is called under condition Z
```

Record the exact locator, source file, snapshot, content hash, method, and Agent/tool.

### 5.2 Interpretation

An interpretation is a reasoned explanation of one or more observations. Examples:

```text
ATR may determine the price-bin size.
The script may depend on a higher-timeframe series.
This plotted condition may be intended as an entry trigger.
```

Interpretations MUST:

- reference their observations;
- state method and limitations;
- carry a confidence value only when useful;
- use a review status such as `requires_review` when not verified;
- remain distinct from observations.

The Agent MUST NOT rewrite an interpretation as a fact merely because it sounds plausible.

### 5.3 Evidence

Evidence is the traceable support or contradiction for a claim. Valid evidence may be:

```text
source observation
source documentation
unit test
experiment result
external reference
```

Evidence MUST include a locator and provenance. A claim without traceable evidence is `untraceable` and cannot become validated knowledge.

### 5.4 Finding

A finding is an evidence-backed research conclusion. It MUST state:

```text
statement
knowledge_status
method
evidence_refs
limitations
created_at
```

A finding is not a production rule. Promotion to validated knowledge requires reproducible evidence and review under the defined protocol.

## 6. Provenance is mandatory

Every derived record MUST be traceable through:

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

At minimum, retain:

```text
source_file_id
source_snapshot_id
relative_path
content_hash
locator
method
created_at
agent_or_tool
```

Experiment records additionally require dataset snapshot, protocol, code revision, and execution environment.

If a path, hash, snapshot, or locator cannot be established, mark the record `untraceable` and do not present it as verified.

## 7. Classification is not understanding

Phase 2 classification is routing metadata. It may identify:

```text
artifact type
language and version
domain and tags
source status
observable risk patterns
scope such as multi-symbol or multi-timeframe
```

Classification MUST NOT silently assert:

```text
repaints
effective
safe
profitable
causal
```

For example:

```text
Observation: request.security() detected.
Interpretation: possible multi-timeframe dependency.
Status: requires_review.
```

The Agent must not call a script repainting without evidence of the relevant execution behavior.

## 8. Keep concepts separate

The Agent MUST distinguish:

```text
concept          = what idea the artifact relates to
algorithm        = how a computation is performed
component_role   = what a code component does in the artifact
feature          = a calculated or observable value
signal           = a rule/event producing an actionable output
```

The following shortcuts are forbidden:

```text
feature == signal
concept == algorithm
plot == entry signal
indicator == profitable strategy
similarity == duplicate
```

One file may contain multiple artifacts. One artifact may implement several concepts, algorithms, features, and signals.

## 9. Similarity and history

Heuristic similarity is always a candidate relationship:

```text
similarity_score
similarity_method
similarity_status: candidate | reviewed | confirmed | rejected
duplicate_type
```

Never overwrite historical classifications, interpretations, experiment results, or findings. When new evidence conflicts with an older record:

1. preserve the older record;
2. create a new record or revision;
3. link the contradiction;
4. explain which evidence changed the assessment;
5. retain both records for auditability.

## 10. Experiments

Before running an experiment, the Agent MUST define or identify:

```text
research question
hypothesis
dataset snapshot
symbols and timeframe
date range
entry and exit rules
fees and slippage
position sizing
train/test or walk-forward method
purge/embargo requirements
deduplication rule
metrics
minimum sample size
```

The Agent MUST:

- pre-register the hypothesis when practical;
- keep the dataset immutable;
- record failed, negative, and inconclusive results;
- distinguish exploratory results from confirmatory results;
- report sample size and limitations;
- use median and risk metrics where outliers can distort the mean;
- avoid selecting a rule after inspecting the test result;
- never change a production rule automatically after a backtest.

A backtest is evidence about one protocol and dataset. It is not universal proof of effectiveness.

## 11. Ground-truth rules

The Agent MUST NOT automatically treat any of the following as ground truth:

```text
heuristic classification
keyword or pattern match
Agent interpretation
similarity score
backtest result
historical analogy
model confidence
```

Ground truth must come from an explicitly identified source, test oracle, or validated experiment protocol. When ground truth is unavailable, write `unknown`, `unverified`, or `requires_review` rather than filling the gap with inference.

Numeric confidence never replaces evidence, sample size, or review.

## 12. Research questions and BTC crash work

BTC crash prediction is an ordinary research question in the Experiment layer. It does not receive permission to bypass:

```text
query-before-read
provenance
observation/interpretation separation
dataset and protocol definition
out-of-sample validation
raw read-only rules
```

Crash research must not modify the source corpus or distort the foundation schema to fit one strategy or one market event.

## 13. Human approval gates

Human review is required before:

- changing this protocol or `SCHEMA.md`;
- changing controlled vocabularies or lifecycle states;
- confirming a duplicate relationship from a heuristic;
- promoting an interpretation to validated knowledge;
- declaring a signal effective, robust, safe, or production-ready;
- changing production trading logic;
- adding a new source snapshot that replaces an existing operational reference;
- modifying raw corpus files.

The Agent may prepare a proposal and evidence package, but must not silently perform these actions.

## 14. Safe response format

For each research task, the Agent should report:

```text
Question:
Candidate selection:
Files read:
Observations:
Interpretations:
Evidence:
Experiment/protocol:
Result:
Limitations:
Status:
Next query:
```

Use precise language:

```text
Observed: directly present in source or result.
Inferred: interpretation based on observations.
Supported: backed by the recorded evidence.
Contradicted: opposed by recorded evidence.
Unknown: not established.
```

## 15. Stop conditions

Stop and ask for human direction when:

- the task requires modifying raw corpus;
- provenance is missing or ambiguous;
- the registry and filesystem disagree;
- a requested conclusion exceeds available evidence;
- the experiment lacks a defined dataset or protocol;
- the result depends on unavailable historical data;
- a proposed change would overwrite history;
- the Agent detects a possible license or access restriction.

When stopping, preserve all existing records and report the exact blocker.
