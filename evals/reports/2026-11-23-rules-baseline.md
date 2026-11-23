# Rules-only baseline: 2026-11-23

- **Rules version:** `rules-v1` (`src/amlens/modules/monitoring/rules.py`)
- **Dataset:** ibm-amlworld-hi-small (synthetic), warehouse ADR 0001
- **Splits:** train Sep 01 to Sep 06, validation Sep 07 to Sep 08, test Sep 09 to Sep 10
- **Cost:** no model calls; train 17s, validation 12s, test 10s (load + rules)
- **Raw numbers:** `2026-11-23-rules-baseline.json`

## Summary (written after the run)

**What changed:** this is the first baseline. There's no previous run to compare with.

**Headline (test split, Sep 9–10):**
- the rules cover **37.9%** of laundering transactions
- with **~2,000 alerts per day**
- and **3.7%** alert precision

That is the number XGBoost and the agents must beat. Recall on true laundering is the safety metric (CLAUDE.md rule 3), so any later "fewer false positives" claim must be reported next to the recall it costs.

**Per rule (test):**
- R1 fan-out (4-day rolling window, overlapping windows merged into one alert) carries the most recall (20%).
- R2 fan-in has the best precision (6.6%).
- R3 pass-through (1.6% recall, 0.7% precision) is close to random. See the error analysis.
- R4 structuring catches almost nothing. The synthetic data doesn't simulate structuring (notebook 03, R4.1).

**Blind spots:** recall is below 10% on **STACK, BIPARTITE and RANDOM** in test, and CYCLE is at 14.5%. These are multi-hop shapes that per-account rules can't see, so they're the target for graph analysis (Week 2).

**Honesty notes:**
- **The test split isn't fully held out for rules-v1.** The thresholds were chosen in notebooks 02/03 on all of Sep 1–10, before the splits were fixed. From rules-v2 on, tuning uses train/validation only.
- **Split edges cut episodes.** Each split is evaluated on its own, so a scheme crossing a boundary is split. Recall is a little lower than the full Sep 1–10 run (42%).
- **"(no pattern)" laundering (~50% recall) is partly inflated** by giant bank-70 accounts, whose alerts contain some laundering by chance (notebook 02, R1.3).
- **Alert precision counts an alert as true if any evidence transaction is laundering.** For huge accounts this is generous.

**Error analysis:** `evals/error_analysis/monitoring_rules.md`

## train (2,530 laundering transactions)

| rule | alerts | alerts_per_day | true_alerts | alert_precision | laundering_tx_covered | tx_recall |
|---|---|---|---|---|---|---|
| R1_FAN_OUT | 2067 | 344 | 43 | 0.0208 | 584 | 0.2308 |
| R2_FAN_IN | 4020 | 670 | 265 | 0.0659 | 415 | 0.164 |
| R3_PASS_THROUGH | 6794 | 1132 | 35 | 0.0052 | 51 | 0.0202 |
| R4_STRUCTURING | 401 | 67 | 1 | 0.0025 | 1 | 0.0004 |
| ALL | 13282 | 2214 | 344 | 0.0259 | 1043 | 0.4123 |

**Recall by typology (all rules):**

| typology | laundering_tx | covered | recall |
|---|---|---|---|
| (no pattern) | 1218 | 620 | 0.509 |
| SCATTER-GATHER | 253 | 152 | 0.601 |
| GATHER-SCATTER | 239 | 78 | 0.326 |
| STACK | 199 | 12 | 0.06 |
| BIPARTITE | 148 | 3 | 0.02 |
| FAN-OUT | 147 | 81 | 0.551 |
| FAN-IN | 135 | 63 | 0.467 |
| CYCLE | 122 | 22 | 0.18 |
| RANDOM | 69 | 12 | 0.174 |

## validation (1,036 laundering transactions)

| rule | alerts | alerts_per_day | true_alerts | alert_precision | laundering_tx_covered | tx_recall |
|---|---|---|---|---|---|---|
| R1_FAN_OUT | 581 | 290 | 31 | 0.0534 | 222 | 0.2143 |
| R2_FAN_IN | 1250 | 625 | 71 | 0.0568 | 119 | 0.1149 |
| R3_PASS_THROUGH | 2592 | 1296 | 12 | 0.0046 | 15 | 0.0145 |
| R4_STRUCTURING | 125 | 62 | 2 | 0.016 | 2 | 0.0019 |
| ALL | 4548 | 2274 | 116 | 0.0255 | 353 | 0.3407 |

**Recall by typology (all rules):**

| typology | laundering_tx | covered | recall |
|---|---|---|---|
| (no pattern) | 379 | 193 | 0.509 |
| STACK | 150 | 11 | 0.073 |
| SCATTER-GATHER | 134 | 70 | 0.522 |
| GATHER-SCATTER | 96 | 23 | 0.24 |
| CYCLE | 66 | 0 | 0.0 |
| FAN-OUT | 64 | 33 | 0.516 |
| FAN-IN | 60 | 20 | 0.333 |
| BIPARTITE | 49 | 0 | 0.0 |
| RANDOM | 38 | 3 | 0.079 |

## test (956 laundering transactions)

| rule | alerts | alerts_per_day | true_alerts | alert_precision | laundering_tx_covered | tx_recall |
|---|---|---|---|---|---|---|
| R1_FAN_OUT | 953 | 476 | 40 | 0.042 | 194 | 0.2029 |
| R2_FAN_IN | 1489 | 744 | 98 | 0.0658 | 158 | 0.1653 |
| R3_PASS_THROUGH | 1480 | 740 | 10 | 0.0068 | 15 | 0.0157 |
| R4_STRUCTURING | 116 | 58 | 1 | 0.0086 | 1 | 0.001 |
| ALL | 4038 | 2019 | 149 | 0.0369 | 362 | 0.3787 |

**Recall by typology (all rules):**

| typology | laundering_tx | covered | recall |
|---|---|---|---|
| (no pattern) | 371 | 191 | 0.515 |
| GATHER-SCATTER | 127 | 46 | 0.362 |
| SCATTER-GATHER | 110 | 63 | 0.573 |
| STACK | 84 | 6 | 0.071 |
| FAN-OUT | 65 | 24 | 0.369 |
| FAN-IN | 57 | 21 | 0.368 |
| CYCLE | 55 | 8 | 0.145 |
| BIPARTITE | 44 | 3 | 0.068 |
| RANDOM | 43 | 0 | 0.0 |
