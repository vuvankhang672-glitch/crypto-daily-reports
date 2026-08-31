# Research Knowledge Infrastructure Schema

Version: 0.1
Status: logical design
Scope: registry and research knowledge for the immutable `tradingview/` and `github/` corpora.

This document defines entities, relationships, provenance, and lifecycle rules. It is implementation-neutral: it does not define SQLite tables, scanners, regexes, embeddings, translators, or backtest code.

## 1. Purpose

The registry enables an Agent to:

```text
find -> read -> understand -> compare -> experiment -> accumulate evidence
```

It is not a source-code database. Source remains on the filesystem and is addressed through provenance records.

## 2. Repository boundary

```text
indicators/
├── tradingview/       RAW / READ ONLY
├── github/            RAW / READ ONLY
└── _registry/         generated metadata + research knowledge
```

Raw corpus rules:

- Agents must not edit, move, rename, overwrite, or refactor raw files.
- Translations, normalized copies, annotations, experiments, and reports live outside the raw corpus.
- Every raw file is identified by a content hash and a source path relative to the corpus root.
- A changed source is a new snapshot/version, never a silent overwrite of an old record.

Registry rules:

- The registry stores metadata, classifications, observations, interpretations, relationships, provenance, evidence, experiments, and findings.
- The registry does not store thousands of source bodies as its canonical representation.
- To read source, an Agent queries provenance, resolves the file path, verifies the hash when required, and reads the filesystem.

## 3. Layers

### 3.1 Source

What exists in the corpus:

```text
repository -> source_snapshot -> file -> artifact
```

### 3.2 Classification

Deterministic or heuristic facts about a file:

```text
file -> artifact_type
file -> domain
file -> basic_tag
file -> source_status
file -> risk_observation
```

Classification is a routing aid. It is not a semantic conclusion.

### 3.3 Analysis

Agent-produced research drafts:

```text
artifact -> observation
observation -> interpretation
artifact -> concept_candidate
artifact -> algorithm_candidate
artifact -> feature_candidate
artifact -> signal_candidate
```

Analysis may be uncertain and must retain method, confidence, and evidence references.

### 3.4 Experiment

A reproducible test of a hypothesis:

```text
research_question -> hypothesis -> experiment
experiment -> dataset_snapshot
experiment -> protocol
experiment -> result
```

### 3.5 Knowledge

Evidence-backed conclusions:

```text
result + evidence -> finding
finding -> knowledge_status
```

A draft interpretation is never automatically promoted to a validated finding.

## 4. Core entities

### 4.1 Repository

A source collection such as a GitHub repository or TradingView export.

Required attributes:

```text
repository_id
name
kind: github | tradingview | local_collection
root_path
origin_url: optional
license: optional
```

### 4.2 Source snapshot

The state of a repository or collection at a point in time.

```text
snapshot_id
repository_id
captured_at
revision: commit, export date, or null
manifest_hash
status: immutable | superseded
```

A snapshot makes later changes auditable.

### 4.3 File

One raw filesystem object.

```text
file_id
snapshot_id
relative_path
extension
byte_size
content_hash
language: optional
parse_status: unknown | parsed | partial | failed | not_applicable
source_status: present | deleted | inaccessible | unsupported
```

`relative_path + snapshot_id` identifies location. `content_hash` identifies content.

### 4.4 Artifact

A logical thing implemented or described by a file. One file may contain multiple artifacts.

```text
artifact_id
file_id
name
artifact_type: indicator | strategy | library | alert_system | example | dataset | tool | documentation | unknown
language
version: optional
scope: single_symbol | multi_symbol | multi_timeframe | unknown
status: candidate | accepted | retired
```

Do not assume one file equals one indicator.

### 4.5 Domain and tag

Controlled routing labels.

```text
domain: trend | momentum | oscillator | volatility | volume |
        market_structure | statistics | cycles | filters |
        risk | execution | other

tag: free but normalized label
```

A file or artifact may have multiple domains and tags.

### 4.6 Concept

A research concept shared by multiple artifacts.

Examples:

```text
Volume Profile
VWAP
RSI divergence
ATR volatility scaling
```

```text
concept_id
canonical_name
aliases
status: candidate | reviewed | accepted | retired
```

A concept is not an algorithm and not proof of effectiveness.

### 4.7 Algorithm

A computational procedure extracted from an artifact or described by a research source.

```text
algorithm_id
name
description
input_definition
output_definition
status: candidate | reviewed | accepted | contradicted | retired
```

Example: `ATR_adaptive_binning`.

### 4.8 Component role

The role of a code component within an artifact.

Examples:

```text
historical_profile
realtime_profile
POC_visualization
signal_filter
risk_manager
```

### 4.9 Feature

A calculated or observable value produced by an artifact or experiment.

```text
feature_id
name
definition
unit
availability: historical | realtime | end_of_bar | unknown
lookahead_risk: none_observed | requires_review | confirmed
```

A feature is not a trading signal.

### 4.10 Signal

A rule or event that produces an actionable output under a defined context.

```text
signal_id
name
entry_definition
exit_definition: optional
context_definition
status: candidate | tested | supported | contradicted | retired
```

A plotted value, label, or feature is not automatically a signal.

### 4.11 Research question and hypothesis

```text
research_question_id
question
scope
status: open | active | answered | abandoned
```

```text
hypothesis_id
research_question_id
statement
pre_registered_at: optional
status: proposed | tested | supported | contradicted | inconclusive
```

### 4.12 Dataset snapshot

The exact data used by an experiment.

```text
dataset_id
name
source_paths_or_urls
snapshot_hash
symbols
timeframes
date_range
bar_count
as_of_time
known_limitations
```

A dataset snapshot must be immutable for a reproducible experiment.

### 4.13 Protocol

The rules that define an experiment before results are evaluated.

```text
protocol_id
entry_rule
exit_rule
fees
slippage
position_sizing
train_test_or_walk_forward
purge_embargo
deduplication_rule
metrics
minimum_sample_size
```

### 4.14 Experiment and result

```text
experiment_id
hypothesis_id
protocol_id
dataset_id
code_revision
started_at
status: planned | running | completed | failed | invalidated
```

```text
result_id
experiment_id
metrics
sample_size
confidence_interval: optional
artifacts
limitations
reproducibility_status
```

### 4.15 Evidence

A traceable support or contradiction for a claim.

```text
evidence_id
kind: source_observation | documentation | experiment_result | test | external_reference
source_ref
locator: file line, symbol, output row, or URL fragment
supports_claim: optional
strength: weak | moderate | strong
```

Evidence is a record of support, not the claim itself.

### 4.16 Finding and knowledge item

```text
finding_id
statement
knowledge_status: draft | reviewed | supported | contradicted | inconclusive | retired
method
confidence: optional numeric value
created_at
reviewed_at: optional
```

Every finding must link to at least one evidence record and preserve the chain:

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

## 5. Observation versus interpretation

This boundary is mandatory.

### Observation

A directly inspectable fact from source or experiment:

```text
text: ta.atr(200) * 0.5
kind: code_expression
locator: file + line/symbol
method: deterministic_parser | manual_review | experiment
```

### Interpretation

A reasoned meaning assigned to an observation:

```text
statement: ATR is used to determine price-bin size
based_on: observation_id
method: agent_analysis
confidence: 0.93
status: requires_review
```

An interpretation must never be stored as an observation. Confidence describes the interpretation process; it does not turn the interpretation into fact.

## 6. Provenance requirements

Every derived record must carry or inherit:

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

For an experiment, provenance additionally includes:

```text
dataset_snapshot
protocol
code_revision
execution_environment
```

If provenance is missing, the record is `untraceable` and cannot become validated knowledge.

## 7. Similarity and duplicate candidates

Similarity is evidence for routing, not a final truth claim.

Use:

```text
similarity_score: 0.0..1.0
similarity_method: exact_hash | normalized_code | semantic | manual
similarity_status: candidate | reviewed | confirmed | rejected
duplicate_type: exact | near_duplicate | derivative | related | unknown
```

Do not write `duplicate = true` from a heuristic alone. Two scripts may be semantically related while differing in risk, timeframe, execution, or repaint behavior.

## 8. Confidence and status

Any heuristic or Agent-generated record must include:

```text
method
confidence: optional
status
evidence_refs
limitations
```

Recommended interpretation:

```text
observation       = directly observed
interpretation    = reasoned but not necessarily verified
hypothesis        = testable claim
finding           = experiment-backed result
validated_knowledge = reviewed finding with reproducible evidence
```

A numeric confidence is never a substitute for evidence or sample size.

## 9. Lifecycle

```text
raw file
  -> inventoried
  -> classified
  -> research candidate
  -> analyzed
  -> hypothesis
  -> experimented
  -> result
  -> finding
  -> validated knowledge
```

Allowed transitions must be explicit. In particular:

- `classified` does not imply `analyzed`.
- `analyzed` does not imply `tested`.
- `tested` does not imply `supported`.
- `supported` does not imply universal effectiveness.
- A contradictory result must remain linked, not overwritten.
- Retired knowledge remains auditable.

## 10. Agent operating contract

Agents using this schema must:

1. Query the registry before scanning or reading broad source ranges.
2. Read only candidate files relevant to the research question.
3. Keep raw paths and hashes unchanged.
4. Record observations before interpretations.
5. Separate concept, algorithm, component role, feature, and signal.
6. Attach provenance to every derived claim.
7. Define dataset and protocol before running an experiment.
8. Record negative and inconclusive results.
9. Never promote a heuristic to ground truth silently.
10. Never treat a backtest result as a production rule automatically.

## 11. Explicit non-goals

This schema does not yet decide:

- SQLite table names or indexes
- scanner implementation
- Pine parser or regex rules
- embeddings or vector search
- Pine-to-Python translation
- backtest engine design
- production trading logic
- crash prediction rules

BTC crash prediction is one possible research question in the Experiment layer, not a special foundation-layer concept.

## 12. Minimal example: Swing Profile

```text
file: tradingview/.../Swing-Profile.pine
artifact_type: indicator
classification_domains: volume, market_structure

observations:
  - ta.atr(...) detected
  - volume series detected
  - swing/high-low logic detected
  - array operations detected

interpretation_candidates:
  - concept: Volume Profile
  - concept: Swing Analysis
  - algorithm: swing_detection
  - algorithm: ATR_adaptive_binning
  - algorithm: volume_distribution
  - feature: total_volume
  - feature: buy_volume
  - feature: sell_volume
  - feature: volume_delta
  - component_role: POC_visualization

research_question:
  Does this implementation provide a robust volume-based signal under a fixed protocol?

result:
  unknown until a dataset and experiment protocol are defined.
```

The example intentionally stops before claiming that the indicator is effective.
