# Alert queue (rules + scorer): 2026-12-07

- **Queue:** `queue-v1` (`src/amlens/modules/scoring/queue.py`): every rule alert gets a risk score + 3 reasons; the model adds 500 alerts/day
- **Model:** `models:/amlens-scorer/1` (registered version 1)
- **Dataset:** ibm-amlworld-hi-small (synthetic), warehouse ADR 0001
- **Splits:** validation Sep 07 to Sep 08, test Sep 09 to Sep 10
- **Cost:** no model calls; 90s
- **Raw numbers:** `2026-12-07-alert-queue.json`

## Summary (written after the run)

**What changed:** this is the first run of the full queue. The rule alerts now carry a risk score, and the model adds alerts of its own. The model and features are unchanged from `2026-12-07-scorer-v1.md` (registry version 1). Recall is defined as in the rules baseline: laundering transactions inside the evidence of the alerts worked ÷ all laundering transactions in the split. A model alert's evidence is every payment its account sent that day.

**Headline (test split, Sep 9–10):**

| Queue | Alerts/day | Laundering caught | Alerts that are real |
|---|---|---|---|
| Rules only (baseline) | 2,019 | 37.9% | 3.7% |
| **Rules + 500 model alerts/day (queue-v1), all worked** | 2,519 (+25%) | **67.5%** | 8.5% |
| Same queue, ranked by score, only the rules' workload | 2,019 | 60.2% | 8.7% |
| Model only, top 2,019/day (reference) | 2,019 | 64.8% | 10.5% |

- **The biggest gains are on patterns the rules can't see:** STACK 7% → 66%, RANDOM 0% → 67%, BIPARTITE 7% → 55%, CYCLE 15% → 64%.
- **N = 500 was chosen on validation, before test was run with this code.** On validation, 0 → 250 → 500 model alerts/day bought +25 then +5 points of recall. After 500, each extra 100 alerts a day buys about 1 point.

**Honesty notes:**
- **Ranking alone loses to "model only" at the same workload** (60.2% vs 64.8%). Rule alerts take capacity even when their score is low, and 80% of R2 fan-in alerts have no score (see below). We keep every rule alert anyway. Regulators expect rule coverage, and rule 3 (recall is the safety metric) forbids dropping alerts quietly.
- **Rule alerts without a score:** 1,175 of 1,489 R2 fan-in alerts on test (83 of them contain laundering). The model scores sender-days, and a fan-in account often just receives that day. These alerts sort last in the queue. Fix: receiver-side features (features-v2).
- **The model only sees one account and one day at a time.** The remaining misses are mostly multi-hop schemes (STACK, BIPARTITE, CYCLE) ranked between 500 and 10k that day: see `evals/error_analysis/scorer.md`. Graph features are next.
- **Validation was used to choose N**, so validation is optimistic. Test was run once with the final settings.
- **Still far from the PRD target (recall ≥ 0.95).**
- **Synthetic labels** (IBM AMLworld).

## validation (1,036 laundering transactions, rules 2,274 alerts/day)

| queue | alerts_per_day | tx_recall | precision |
|---|---|---|---|
| model only, top 2,274/day | 2,274 | 0.7056 | 0.1071 |
| rules only | 2,274 | 0.3407 | 0.0255 |
| rules + 100 model/day | 2,374 | 0.5222 | 0.0537 |
| rules + 100 model/day, ranked, rules' workload | 2,274 | 0.5183 | 0.0547 |
| rules + 250 model/day | 2,524 | 0.5936 | 0.0693 |
| rules + 250 model/day, ranked, rules' workload | 2,274 | 0.5792 | 0.0728 |
| rules + 500 model/day | 2,774 | 0.6438 | 0.0739 |
| rules + 500 model/day, ranked, rules' workload | 2,274 | 0.5985 | 0.0776 |
| rules + 1,000 model/day | 3,274 | 0.6969 | 0.0719 |
| rules + 1,000 model/day, ranked, rules' workload | 2,274 | 0.6409 | 0.0888 |
| rules + 2,000 model/day | 4,274 | 0.7568 | 0.0629 |
| rules + 2,000 model/day, ranked, rules' workload | 2,274 | 0.6998 | 0.1025 |

**Recall by typology:** rules only vs the chosen queue (rules + 500 model/day, all worked)

| typology | laundering_tx | rules_only | chosen_queue |
|---|---|---|---|
| (no pattern) | 379 | 0.509 | 0.549 |
| STACK | 150 | 0.073 | 0.56 |
| SCATTER-GATHER | 134 | 0.522 | 0.918 |
| GATHER-SCATTER | 96 | 0.24 | 0.75 |
| CYCLE | 66 | 0.0 | 0.652 |
| FAN-OUT | 64 | 0.516 | 0.875 |
| FAN-IN | 60 | 0.333 | 0.7 |
| BIPARTITE | 49 | 0.0 | 0.388 |
| RANDOM | 38 | 0.079 | 0.526 |

**Rule alerts the model can't score** (the account sent nothing in the window):

| rule_id | alerts | unscored | unscored_with_laundering |
|---|---|---|---|
| R1_FAN_OUT | 581 | 0 | 0 |
| R2_FAN_IN | 1,250 | 1,035 | 60 |
| R3_PASS_THROUGH | 2,592 | 178 | 5 |
| R4_STRUCTURING | 125 | 0 | 0 |

## test (956 laundering transactions, rules 2,019 alerts/day)

| queue | alerts_per_day | tx_recall | precision |
|---|---|---|---|
| model only, top 2,019/day | 2,019 | 0.6475 | 0.1048 |
| rules only | 2,019 | 0.3787 | 0.0369 |
| rules + 100 model/day | 2,119 | 0.5209 | 0.0602 |
| rules + 100 model/day, ranked, rules' workload | 2,019 | 0.5094 | 0.0599 |
| rules + 250 model/day | 2,269 | 0.6025 | 0.076 |
| rules + 250 model/day, ranked, rules' workload | 2,019 | 0.569 | 0.077 |
| rules + 500 model/day | 2,519 | 0.6747 | 0.0846 |
| rules + 500 model/day, ranked, rules' workload | 2,019 | 0.6015 | 0.0874 |
| rules + 1,000 model/day | 3,019 | 0.7291 | 0.0798 |
| rules + 1,000 model/day, ranked, rules' workload | 2,019 | 0.6402 | 0.0971 |
| rules + 2,000 model/day | 4,019 | 0.7667 | 0.0656 |
| rules + 2,000 model/day, ranked, rules' workload | 2,019 | 0.6506 | 0.1015 |

**Recall by typology:** rules only vs the chosen queue (rules + 500 model/day, all worked)

| typology | laundering_tx | rules_only | chosen_queue |
|---|---|---|---|
| (no pattern) | 371 | 0.515 | 0.558 |
| GATHER-SCATTER | 127 | 0.362 | 0.748 |
| SCATTER-GATHER | 110 | 0.573 | 0.927 |
| STACK | 84 | 0.071 | 0.655 |
| FAN-OUT | 65 | 0.369 | 0.908 |
| FAN-IN | 57 | 0.368 | 0.684 |
| CYCLE | 55 | 0.145 | 0.636 |
| BIPARTITE | 44 | 0.068 | 0.545 |
| RANDOM | 43 | 0.0 | 0.674 |

**Rule alerts the model can't score** (the account sent nothing in the window):

| rule_id | alerts | unscored | unscored_with_laundering |
|---|---|---|---|
| R1_FAN_OUT | 953 | 1 | 0 |
| R2_FAN_IN | 1,489 | 1,175 | 83 |
| R3_PASS_THROUGH | 1,480 | 2 | 2 |
| R4_STRUCTURING | 116 | 0 | 0 |
