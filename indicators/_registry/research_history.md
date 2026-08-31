# Research History — Cycle-Bottom Feature (🟢/🔥)

> Protocol: research loop — query registry → candidate → experiment → MFE/MAE → robustness → OOS → verdict.
> Production: 🔒 NEVER modified by research. Only `SUPPORTED` candidates are brought to human review.

## Feature under study

**Cycle-Bottom Alert (BTC/ETH/SOL)**
- Baseline: `deep_ok` (dd from ATH ≤ BTC -60% / ETH -70% / SOL -80%) AND `recovery_14d` (V3-style green candle + ret≥3% + cpos≥60% within 14d)
- Signal levels: EARLY_WARNING / BOTTOM_ZONE 🟢 / CONFIRMED_BOTTOM 🔥
- Known baseline issue: LUNA 2022-05-12 false positive (dd -61.3% passes -60% threshold but cycle bottom was -77%)

---

## Round 1 — Decycler Regime Filter (C2)

**Candidate**: `decycler-momentum-regime-filter-charonquant.pine` (CharonQuant)
**Concept**: Ehlers highpass decycler + PMO momentum → bull regime filter (decycler up AND pmo bull)

| Metric | Baseline | Baseline + C2 |
|---|---|---|
| BTC fires (2018-2026) | 729 | 111 (-85%) |
| ETH fires | 922 | 165 (-82%) |
| SOL fires | 544 | 81 (-85%) |
| Cycle bottoms preserved | 3/3 | 3/3 |
| LUNA 2022-05 blocked | ❌ | ✅ |

**MFE/MAE deep-dive (why it FAILED):**
- 83-93% of removed fires have MFE ≥ +10% (90d forward)
- Removed fires NEAR cycle bottoms: median MFE +43.9% (BTC), +59.4% (ETH), +99.1% (SOL)
- ETH/SOL removed fires have HIGHER median MFE than kept fires
- Removed examples: BTC 2019-04 MFE +160-180%, ETH 2020-10 MFE +265-284%, SOL 2023-09 MFE +466-558%
- MAE of removed fires mostly -1% to -6% (low risk)

**Mechanism**: C2 = late momentum confirmation. Baseline fires EARLY at bottom (high MFE); C2 only fires after momentum already turned (fewer, safer-looking, but discards the best early entries).

**Robustness**: 8/11 param sets stable; sensitive when first/second ≥ 25-30 (loses a cycle). Temporal OOS: effect persists out-of-sample (fires still reduced, cycles kept), but MFE loss persists too.

**Verdict**: **REJECTED** — precision gain < recall loss. Trade-off recall for precision, not an improvement for this feature.

**Registry file**: `github/openclaw-tradingview/pinescript/momentum/decycler-momentum-regime-filter-charonquant.pine`
**DB observation**: kind='finding', status='REJECTED'

---

## Round 1 — Pi Cycle (C1) / BMPM technical (C3)

| Candidate | Verdict | Reason |
|---|---|---|
| Pi Cycle (SMA111 vs SMA350×2) | REDUNDANT | No fire reduction (729→729 BTC), doesn't block LUNA; baseline deep_ok already covers price-below-long-MA |
| BMPM technical (MA50<MA200 + dd252<-15%) | REJECTED | Minimal reduction (729→506), doesn't block LUNA; can't distinguish local bottom from cycle bottom |

---

---

## Round 2 — Volume / Participation filters (C4–C7)

> Research question (user-approved): find concepts that distinguish **local-bottom vs cycle-bottom** by an INDEPENDENT mechanism. LUNA is a VALIDATION case, NOT the optimization target (anti target-leakage).
> All 4 candidates are OHLCV-pure (BTC/ETH/SOL daily), from registry `github/pinescript/indicators/volume/*`.

| # | Candidate | Source | Concept | LUNA blocked | BTC cycle | ETH cycle | SOL cycle |
|---|---|---|---|---|---|---|---|
| C4 | CMF(20) > 0 | `cmf.pine` | Money flow positive = accumulation | ✅ | 3/3 | 3/3 | 1/1 |
| C5 | OBV 26w slope > 0 | `obv.pine` | OBV higher-low = accumulation divergence | ✅ | 3/3 | **2/3** ⚠️ | 1/1 |
| C6 | MFI(14) > 50 | `mfi.pine` | Volume-weighted buying pressure | ✅ | 3/3 | 3/3 | 1/1 |
| C7 | VO(10,30) < 0 | `vo.pine`+`vroc.pine` | Volume dry-up = participation exhaustion | ✅ | 3/3 | 3/3 | 1/1 |

**Fire reduction (days_fire):**

| Coin | BASE | +C4 | +C5 | +C6 | +C7 |
|---|---|---|---|---|---|
| BTC | 729 | 384 | 326 | 404 | 349 |
| ETH | 922 | 589 | 487 | 496 | 442 |
| SOL | 544 | 196 | 260 | 302 | 307 |

**MFE/MAE deep-dive (why ALL FAILED — same pattern as C2):**

| Coin | Filter | Removed | % removed MFE≥+10% | Removed near-cycle median MFE | Top removed MFE |
|---|---|---|---|---|---|
| BTC | C4 CMF | 345/729 | 88.4% | +29.6% | 2019-03 +139% |
| BTC | C5 OBV | 403/729 | 85.4% | +43.9% | 2020-03 +105% |
| BTC | C6 MFI | 325/729 | **92.3%** | +32.0% | 2019-03 +139% |
| BTC | C7 VolExh | 380/729 | 82.9% | +16.9% | 2019-04 +180% |
| ETH | C4 CMF | 333/922 | 83.2% | +67.9% | 2020-11 +283% |
| ETH | C5 OBV | 435/922 | 82.8% | +73.1% | 2019-03 +159% |
| ETH | C6 MFI | 426/922 | 83.1% | +59.6% | 2020-10 +265% |
| ETH | C7 VolExh | 480/922 | 83.3% | +22.3% | 2020-11 +303% |
| SOL | C4 CMF | 348/544 | 92.0% | +119.4% | 2023-09 +558% |
| SOL | C5 OBV | 284/544 | 94.0% | +100.4% | 2023-10 +471% |
| SOL | C6 MFI | 242/544 | 94.2% | +123.8% | 2023-09 +337% |
| SOL | C7 VolExh | 237/544 | 91.1% | +25.7% | 2023-10 +488% |

**Key evidence:**
- Every filter blocks LUNA (1-19 fires at 2022-05, MFE +8.7% to +11.1%) — BUT also removes 82-94% of fires with MFE ≥ +10%
- All remove fires near cycle bottoms with HIGH median MFE (+17% to +124%) — the exact early entries the feature exists for
- LUNA fires themselves have LOW MFE (+8.7-11.1%) → the filter IS doing something right, but it cannot separate LUNA from good signals; it separates by participation state which correlates with timing (late = post-confirmation)
- C5 additionally loses ETH cycle coverage 3/3 → 2/3
- C6 MFI>50 is the worst: 92-94% of removed fires have MFE ≥ +10%
- C7 volume dry-up is the least harmful near-cycle (removed near-cycle median +16.9-25.7%) but still kills top signals (+180% BTC, +303% ETH, +488% SOL)

**Mechanism (unifying)**: ALL volume/participation filters are **state-of-the-world confirmations that lag the price bottom**. Baseline `deep_ok+rec14` fires AT the bottom (when volume participation is still chaotic). CMF/OBV/MFI/VO only turn favorable AFTER the early rally has begun — so they systematically discard the highest-MFE early entries. Volume data in crypto at cycle bottoms does not precede price; it coincides or follows.

**Robustness**: Not run — MFE/MAE verdict is decisive (82-94% good-signal loss cannot be recovered by any parameter choice; the trade-off is structural, not tuning-dependent).

**Verdict**: **REJECTED (all 4)** — same precision<recall trade-off as C2. Volume/participation confirmation is not a viable discriminator for this feature.

**Registry files**: `github/pinescript/indicators/volume/{cmf,obv,mfi,vo,vroc}.pine`
**DB observations**: kind='finding', status='REJECTED' (obs 55187-55190)

---

## Research knowledge so far

| Candidate | Verdict | Core reason |
|---|---|---|
| C1 Pi Cycle | REDUNDANT | covered by deep_ok |
| C2 Decycler Regime | REJECTED | precision<recall; kills early-entry |
| C3 BMPM technical MA | REJECTED | weak, no LUNA discrimination |
| C4 CMF>0 | REJECTED | 88-92% removed have MFE≥+10% |
| C5 OBV trend>0 | REJECTED | 83-94% removed good; loses ETH cycle |
| C6 MFI>50 | REJECTED | worst: 92-94% removed good |
| C7 Volume exhaustion | REJECTED | 83-91% removed good |

**Structural insight (important)**: Every confirmation-style filter tested so far (momentum, regime, volume, participation) FAILS because baseline fires at the bottom, and any filter that waits for "confirmation" discards the highest-MFE early entries. The discriminator between local-bottom and cycle-bottom must NOT be a post-hoc confirmation — it must be a property measurable AT the fire date (e.g., depth/quality of the decline itself, or a risk-gate that only excludes extreme cases).

**Baseline weakness identified**: LUNA-style local bottoms between bear legs pass dd-ATH threshold (dd -61.3% vs -60% threshold; true cycle bottom -77%).

## Next research questions (open)

1. ~~Volume/participation confirmation~~ → **RESOLVED: REJECTED (Round 2)** — volume lags price at cycle bottoms
2. Market-structure techniques (e.g., accumulation phase detection) — must verify MFE/MAE of removed fires before any verdict
3. **Risk-gate concepts that do NOT gate entry timing** (only exclude extreme cases — e.g., decline-quality, structure contraction at the low itself) — highest priority next
4. Depth/drawdown-quality measures at fire date (e.g., how far below the bear trend, structure of the low) — measurable AT fire, no lookahead

---

## STOP decision (user, 2026-08-27)

**Status: STOP Round 2. Production 🔒 GIỮ NGUYÊN — no further broad discovery now.**

### Why
- C2, C4, C5, C6, C7 all REJECTED with one repeating pattern: **confirmation-after-bottom filters destroy good early-entries**
- Registry + research_history now function as a real knowledge base: future agents know which mechanism families are proven unsuitable and why

### Next-round admission criteria (STRICT)
A candidate may be researched next only if it satisfies ALL of:

> 1. **Not an ordinary confirmation filter.** Must create information AT the fire date, OR be an extremely selective risk-gate aimed at removing extreme false positives without losing early-entries.
> 2. Computable AS-OF at fire date (no lookahead).
> 3. Mechanism measurably different from rejected families (momentum/regime/volume/participation confirmation, MA cross).

### Priority families (narrow, targeted discovery ONLY)
1. **Decline quality** — quality/speed of the decline itself
2. **Bottom structure** — candle/volatility structure at the bottom zone
3. **Contraction/exhaustion at the fire date itself**
4. **Drawdown shape** — distinguish LUNA-style extreme crash from cycle bottom
5. **Risk gate** (exclude extreme cases) instead of entry confirmation

### Priority internal candidate (already exists in system)
`_bottom_structure_contraction_confirmed` — ALREADY in `crypto_forecast_full.py`. Evaluate this BEFORE searching for new indicators. It is a structure-contraction measure used by tier-1 (BUY 🟢); check its exact definition and whether it can serve as an at-fire-date discriminator.

### Rule if discovery finds nothing
If targeted discovery for the above families finds no candidate passing the criteria → **STOP, do not force a candidate**. Record that the family was searched and exhausted.

### Protocol change (applies from now)
`RESEARCH_PROTOCOL.md` v0.2 — credit-efficient early-exit workflow (Gates A/B/C). No robustness/OOS for mechanism-failed candidates; MFE/MAE attribution runs immediately after the small experiment and REJECTs early-entry killers on the spot.

---

## Order Block causal audit — SMC `ob()` (2026-08-27)

**Research question**: SMC Order Block causal, with a real swing-confirmation delay, still has edge?

**Protocol**: BTC/ETH/SOL daily OHLCV, 700 bars, one `swing_length=10`, pivot confirmed after 10 future bars, BOS signal timestamped at the actual BOS bar, next-open entry, 5d/10d forward close returns, buy-and-hold benchmark. No production changes, no robustness/OOS/sweep.

**Lookahead audit**: PASS for the causal experiment. Signal loop only used bars available through the BOS bar; no `BrokenIndex` or future mitigation was used. Signal timestamps were not assigned to the historical pivot.

| Symbol | Causal bullish OB n | 5d hit / mean | 10d hit / mean | Buy-hold 10d hit / mean |
|---|---:|---:|---:|---:|
| BTC | 15 | 60.0% / +0.20% | 38.5% / -2.73% | 53.1% / +0.56% |
| ETH | 17 | 68.8% / +4.71% | 61.5% / +4.29% | 51.2% / +0.63% |
| SOL | 14 | 58.3% / +2.58% | 27.3% / -4.01% | 48.3% / +0.05% |

**Prior retrospective result**: BTC 92.3% 10d, ETH 82.4%, SOL 100%. The causal delay removes most of the prior apparent edge, especially BTC and SOL; ETH retains only a modest result with a small sample.

**Mechanism**: the prior result was materially dependent on assigning a structure/OB event to an earlier pivot. Once the pivot is only known after confirmation and the signal is timestamped at BOS, the timing advantage largely disappears.

**Verdict**: **REJECTED** under the user decision gate. Stop research for this candidate. Do not move it to production and do not run robustness/OOS/parameter sweep in this round.

---

## Internal risk-gate audit — `_bottom_structure_contraction_confirmed` (2026-08-27)

**Research question**: Can the existing production feature remove extreme/local-bottom false positives at the fire date without removing good early entries?

**Implementation audited**: reads only `High`, `Low`, and `Close`; requires the last 3 candle ranges to satisfy `max <= 12%` and `mean <= 9%`, then requires the minimum Low of the last 3 bars to be higher than the minimum Low of the preceding 5 bars. No production formula was changed.

**Protocol**: one experiment on BTC/ETH/SOL daily data. Baseline fires were the existing research baseline `deep_ok + recovery_14d`; the gate was evaluated on a data slice ending exactly at each fire date; entry was next-day open; MFE/MAE were measured forward 30d/90d. No threshold optimization, sweep, robustness, or OOS.

**Lookahead audit**: **PASS**. Every call to the production implementation received only bars through the fire date. The gate itself has no future-dependent operation.

| Symbol | Baseline fires | Gated fires | Removed | Removed MFE90 median / mean | Removed MAE90 median / mean |
|---|---:|---:|---:|---:|---:|
| BTC | 512 | 303 | 209 (40.8%) | +30.5% / +38.3% | -12.5% / -14.6% |
| ETH | 816 | 499 | 317 (38.8%) | +46.3% / +57.7% | -18.4% / -23.3% |
| SOL | 515 | 241 | 274 (53.2%) | +36.3% / +81.9% | -32.5% / -31.2% |

Baseline MFE90 medians were BTC +29.4%, ETH +46.4%, SOL +35.6%; baseline MAE90 medians were BTC -12.8%, ETH -18.3%, SOL -32.8%. Thus the removed group was not a lower-quality risk tail: its MFE was equal or higher and its MAE was equal or slightly better than baseline.

**Near-cycle-bottom check**: among removed fires within 30 days of a known cycle bottom, counts/MFE90 medians were BTC 48/+31.8%, ETH 78/+46.2%, SOL 28/+93.3%. The gate therefore removes many of the exact high-MFE early-entry fires it must preserve.

**Verdict**: **REJECTED**. The current structure-contraction implementation does not discriminate local-bottom false positives from good early entries; it removes a large share of profitable/high-MFE fires without improving MAE. Stop this candidate. No production change.

---

## STOP Round 3 — admission review for at-fire decline families (2026-08-27)

**Decision**: **STOP — no candidate meets all admission criteria.**

The registry contains no new candidate that simultaneously provides:

1. A mechanism materially different from the already rejected momentum/regime, volume/participation, MA/EMA, decycler, and confirmation families;
2. Verified AS-OF computation at the fire date;
3. Computability from the currently available data.

**Candidates reviewed and excluded**:

- **Leledc Exhaustion Bar** — missing sufficient provenance/formula detail and AS-OF verification.
- **Candle Percent Volatility [Alorse]** — generic candle volatility only; no evidence that it implements a decline-quality or downside-exhaustion mechanism.
- **Drawdown-Distribution-Analysis-DDA** — registry flags lookahead and multi-timeframe risk.

No candidate is promoted to `PROMISING` without an experiment. No further discovery, backtest, robustness/OOS, or parameter sweep is authorized for this family in this round. Production remains unchanged.
