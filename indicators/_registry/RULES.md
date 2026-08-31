# Phase 2 Classification Rules

Version: 0.1
Status: minimal controlled vocabulary and classification rules
Authority: derived from `_registry/SCHEMA.md` and constrained by `_registry/AGENTS.md`

This document defines only Phase 2 routing vocabulary and deterministic or heuristic classification observations. It does not define a scanner, SQL schema, parser implementation, semantic analysis, experiment protocol, or production rule.

## 1. Phase 2 purpose

Phase 2 answers:

```text
What observable kind of artifact is this, and where should research look next?
```

Phase 2 does not answer:

```text
What does the artifact truly mean?
Does it work?
Is it safe, profitable, causal, or production-ready?
Does it repaint?
```

Those are Phase 3 or Phase 4 questions and require evidence.

## 2. Controlled vocabulary

Values must use the vocabulary below unless a record is explicitly marked `unknown` or `other`. New vocabulary requires human review before use.

### 2.1 Repository kind

```text
github
tradingview
local_collection
```

### 2.2 Source status

```text
present
deleted
inaccessible
unsupported
```

### 2.3 Snapshot status

```text
immutable
superseded
```

A superseded snapshot remains valid historical provenance. It is not overwritten.

### 2.4 Parse status

```text
unknown
parsed
partial
failed
not_applicable
```

`failed` describes processing, not source quality or algorithm quality.

### 2.5 Artifact type

```text
indicator
strategy
library
alert_system
example
dataset
tool
documentation
unknown
```

If multiple artifact types are observable in one file, create separate artifact classifications linked to the same file. Do not force one file into one type.

### 2.6 Source language

Use the normalized language name when directly supported by the file extension, repository metadata, or source header. Allowed baseline values:

```text
pine
python
javascript
typescript
json
yaml
markdown
sql
shell
html
css
binary
unknown
```

### 2.7 Pine version

For Pine files, record the version only when an authoritative version declaration or reliable source metadata is present:

```text
v4
v5
v6
unknown
```

A filename or directory name is not authoritative when it conflicts with the source declaration.

### 2.8 Artifact scope

```text
single_symbol
multi_symbol
multi_timeframe
unknown
```

These values describe observable dependencies or explicit documentation. `multi_symbol` and `multi_timeframe` do not imply repainting.

### 2.9 Domain

An artifact may have multiple domains:

```text
trend
momentum
oscillator
volatility
volume
market_structure
statistics
cycles
filters
risk
execution
other
```

Domain is a routing label, not a semantic verdict.

### 2.10 Lifecycle status

For Phase 2 candidate classification:

```text
candidate
accepted
retired
```

`accepted` means the classification was reviewed for registry use. It does not mean the artifact is effective or validated.

### 2.11 Similarity vocabulary

Similarity records must use:

```text
similarity_method: exact_hash | normalized_code | semantic | manual
similarity_status: candidate | reviewed | confirmed | rejected
duplicate_type: exact | near_duplicate | derivative | related | unknown
```

Phase 2 may create candidates. It must not confirm semantic duplication from a heuristic alone.

## 3. Basic tag vocabulary

Tags are normalized routing labels. The following baseline tags may be used when directly observed:

```text
moving_average
ema
sma
wma
rsi
macd
stochastic
adx
a_tr
atr
bollinger_bands
keltner_channels
vwap
volume_profile
volume_delta
obv
money_flow
support_resistance
swing
pivot
fibonacci
trendline
candlestick
market_regime
position_sizing
stop_loss
take_profit
trailing_stop
alerts
backtest
multi_timeframe
multi_symbol
arrays
tables
labels
plots
```

Tags are not exhaustive. A new tag may be proposed as `candidate`, but controlled vocabulary changes require human review.

## 4. Classification rules

### Rule 1: file identity

Record one file only when it is present in a source snapshot. Use:

```text
snapshot_id
relative_path
extension
byte_size
content_hash
```

The path is relative to the corpus root. Never use a temporary absolute path as the source identity.

### Rule 2: language

Assign `language` from the strongest available mechanical evidence in this order:

1. authoritative repository metadata;
2. file extension;
3. unambiguous source header;
4. `unknown`.

Do not infer language from the filename alone when evidence conflicts.

### Rule 3: Pine artifact type

For Pine source, record an artifact type only from observable declarations or explicit metadata:

```text
indicator(...) or study(...)       -> indicator candidate
strategy(...)                      -> strategy candidate
library(...)                       -> library candidate
alert-related declarations/calls  -> alert_system candidate
```

If more than one declaration is present, record all observable candidates and mark the file for review. Do not infer `strategy` merely because an indicator plots buy/sell labels.

### Rule 4: non-Pine artifact type

For non-Pine files, use explicit repository role, file content metadata, or unambiguous filename convention only as classification evidence:

```text
README/docs                    -> documentation candidate
CSV/JSON data collection       -> dataset candidate
backtest/validation executable -> tool candidate
```

If the role is unclear, use `unknown`.

### Rule 5: domain assignment

Assign a domain only when an observable source element, authoritative description, or repository classification supports it. Multiple domains are allowed.

Examples of observations that may support routing:

```text
RSI calculation or explicit RSI reference       -> momentum, oscillator
EMA/SMA/WMA calculation                         -> trend
ATR or volatility calculation                   -> volatility
volume or volume-derived calculation            -> volume
pivot/swing/high-low structure                  -> market_structure
mean, variance, percentile, regression metrics  -> statistics
risk, sizing, stop, target calculations         -> risk
order, fill, commission, execution handling    -> execution
```

These are routing hints. They do not define the artifact's complete meaning.

### Rule 6: basic tags

Add a tag only when the corresponding construct, identifier, declaration, or explicit documentation is observed. A tag records presence, not importance or correctness.

For example:

```text
Observed: an ATR calculation is present.
Tag: atr, volatility.
Not allowed: "ATR gives a reliable volatility signal."
```

### Rule 7: scope

Classify scope from explicit observable dependencies:

```text
multiple ticker/symbol inputs or symbol requests -> multi_symbol candidate
higher/lower timeframe requests or timeframe inputs -> multi_timeframe candidate
otherwise -> single_symbol only when absence is established; else unknown
```

Do not classify repainting, lookahead, correctness, or reliability from scope alone.

### Rule 8: observable risk patterns

Phase 2 may record risk observations, using neutral wording:

```text
request.security() detected
request.security_lower_tf() detected
lookahead-related argument detected
barmerge-related argument detected
realtime/bar-state dependency detected
external symbol dependency detected
external timeframe dependency detected
strategy order logic detected
```

Required status for these observations:

```text
requires_review
```

Forbidden Phase 2 conclusions:

```text
repaints = true
no repaint
safe
unsafe
profitable
causal
```

Those require Phase 3 interpretation and, where applicable, Phase 4 evidence.

### Rule 9: version

Record `v4`, `v5`, or `v6` only from a Pine version declaration or authoritative metadata. If no reliable version exists, record `unknown`; do not guess from syntax style.

### Rule 10: similarity

Phase 2 may produce an exact-hash duplicate candidate when content hashes match. For normalized or semantic similarity, record:

```text
similarity_score
similarity_method
similarity_status: candidate
```

Do not delete, merge, or overwrite either source record based on similarity.

### Rule 11: unavailable source

If a source is deleted, inaccessible, unsupported, or unavailable through the collection process:

```text
source_status: deleted | inaccessible | unsupported
parse_status: not_applicable or failed
```

Do not treat unavailable source as evidence that the artifact is low quality or private unless that fact is separately supported.

### Rule 12: missing evidence

If a classification cannot be supported by a locator, metadata record, content hash, or source snapshot, use `unknown` or `candidate` and record the limitation. Never fill missing data with a confident guess.

## 5. Observation format

Every Phase 2 observation should preserve:

```text
observation
kind: classification_observation | risk_observation | tag_observation
value
locator
source_file_id
source_snapshot_id
relative_path
content_hash
method: deterministic_rule | repository_metadata | manual_review
status: candidate | reviewed | requires_review
limitations
created_at
agent_or_tool
```

This is a record format for existing schema entities, not a new entity definition.

## 6. Promotion boundaries

Phase 2 may promote a classification from `candidate` to `accepted` only after review of the classification evidence.

Phase 2 must not promote:

```text
interpretation -> fact
risk observation -> confirmed risk behavior
indicator -> effective strategy
similarity -> confirmed duplicate
backtest -> ground truth
```

Semantic concepts, algorithms, component roles, features, and signals belong to Phase 3 analysis. Effectiveness and robustness belong to Phase 4 experiments.

## 7. Required provenance

Every classification and observation must be traceable to:

```text
repository
source_snapshot
file
relative_path
content_hash
locator
method
created_at
agent_or_tool
```

If the source is changed, create a new source snapshot and new derived records. Never overwrite historical classification or provenance.

## 8. Phase 2 completion criteria

A Phase 2 run is complete only when:

- every processed file has a source snapshot and content hash;
- classification values use this controlled vocabulary or `unknown`;
- every non-trivial classification has a locator and method;
- risk items are phrased as observations with `requires_review`;
- similarity remains a candidate unless manually confirmed;
- unavailable files are represented explicitly;
- no source body is copied into the registry as canonical data;
- no raw file is modified;
- no semantic effectiveness claim is produced.

## 9. Non-goals

This file does not define:

```text
scanner implementation
SQL tables or indexes
regular expressions
Pine parser implementation
embeddings or vector search
translation rules
backtest implementation
production trading logic
```

Those decisions require separate approved documents and must remain consistent with `SCHEMA.md` and `AGENTS.md`.
