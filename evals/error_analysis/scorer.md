# Error analysis: XGBoost scorer and the alert queue

This is a log of real failures: the example, the cause, the fix (or why it isn't fixed yet). Newest first.
Numbers are from `evals/reports/2026-12-07-alert-queue.json` (model `amlens-scorer` v1, queue-v1: rules + 500 model alerts/day).

**Where the misses are (test, Sep 9–10):** 311 of 956 laundering transactions aren't in any alert. Ranking each missed sender-day among that day's sender-days (75k–215k a day, ~130k on average):

| Model's rank that day | Missed sender-days | Meaning |
|---|---|---|
| top 500 | 1 | the model ranked it high, but a rule alert hid it (#5) |
| 501–2.5k | 102 | just below the cut: more capacity would catch them |
| 2.5k–10k | 131 | the model sees something, but not enough |
| 10k–50k | 64 | looks normal to the model (#1, #2) |
| below 50k | 5 | invisible to a one-account, one-day view |

By typology: (no pattern) 164, GATHER-SCATTER 32, STACK 29, BIPARTITE 20, CYCLE 20, FAN-IN 18, RANDOM 14, SCATTER-GATHER 8, FAN-OUT 6.

| # | Failure | Example / evidence | Cause | Fix / status |
|---|---|---|---|---|
| 6 | The first version of the reasons didn't add up to the score | The contributions of the riskiest row summed to a different probability than `predict_proba` | `pred_contribs` explains **all 301 stored trees** by default; early stopping predicts with 251 | **Fixed:** `iteration_range=(0, best_iteration + 1)`; `test_contributions_add_up_to_the_score` guards it |
| 5 | A rule alert can hide a high-risk account-day | Validation: `148350:812D0C3C0` Sep 8, FAN-OUT launderer, model rank **28** that day, missed. Validation has 4 such cases, test has 1 | Model alerts skip account-days a rule alert already covers, but that rule alert's evidence lists other payments of the account, not the laundering ones | **Open, small:** tried "only R1/R3/R4 alerts hide model alerts" and "nothing hides them". Both were within 1 point on validation, so the simple rule stays. A real analyst reviews the whole account, so evidence-based recall undercounts here |
| 4 | Most fan-in alerts have no score | Test: 1,175 of 1,489 R2 alerts unscored, 83 with laundering | One row = one **sender**-day. A fan-in account that only received money that day has no row | **Open:** features-v2 adds receiver-side rows (money in, distinct senders, then hours until the money leaves) |
| 3 | Multi-hop schemes rank low | Test: STACK and CYCLE accounts with ranks 100k+, e.g. `22:800060E60` Sep 9 (CYCLE, score 0.001): "paid 8 different accounts that day", otherwise ordinary | A laundering hop looks like a normal payment when you see one account. The pattern exists only across accounts | **Planned (Week 2):** graph features (cycle membership, hop distance to known alerts, flow through 2-hop paths) |
| 2 | "(no pattern)" laundering is the biggest miss group | 164 of 311 misses on test; recall 56% vs 93% for SCATTER-GATHER | These laundering payments aren't part of any attempt in IBM's patterns file, so there's no known scheme shape to learn from | **Won't fix for now:** report it separately and watch it after graph features |
| 1 | Score ≠ probability | Average score of M1 alerts is 0.97, but only 28% contain laundering (test: 277 of 1,000) | `scale_pos_weight` ≈ 395 tells the model to over-weight laundering, so the scores are inflated | **By design:** scores are used only to **rank**. They're stored as `risk_score`, never shown as "97% likely". If a probability is ever needed, calibrate it on validation (isotonic) |
