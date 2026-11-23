# Error analysis: monitoring rules

This is a log of real failures: the example, the cause, the fix (or why it isn't fixed yet). Newest first.

| # | Failure | Example / evidence | Cause | Fix / status |
|---|---|---|---|---|
| 7 | Re-running an **overlapping, shorter** range creates near-duplicate alerts | Running Sep 9–10 after Sep 1–10 added 609 alerts (mostly R1) | Multi-day episodes start on different days when the look-back is cut, so the unique key (rule, account, window_start) differs | **Open.** The next iteration extends an existing open alert instead of inserting a new one. Re-running the *same* range is idempotent (0 new). |
| 6 | Pass-through results depended on row order | 10,865 vs 10,885 alerts for the same data | `merge_asof` picks the first outflow among ties in the same minute, and SQL returns rows unordered | **Fixed:** sort by (time, transaction_id) before matching |
| 5 | Dropping repeat rolling-window alerts lost coverage | Fan-out covered 1,012 instead of 1,110 laundering tx | Suppressed windows hid the later days of a scheme | **Fixed:** merge overlapping windows into one alert (an "episode"): 10,742 → 2,456 alerts, full coverage kept |
| 4 | Pass-through is barely better than random | Precision 0.6% vs base rate 0.43% (lift ~1.4×) | Normal accounts also receive and forward similar amounts. The rule only checks the *next* outflow, so 1-in → many-out splits are missed | **Open:** keep as a weak signal and ML feature. Try cumulative outflow over the window. |
| 3 | Structuring finds nothing | 9–10k USD laundering rate 0.32% vs 10–11k 0.35% | The synthetic generator doesn't simulate structuring | **Won't fix (data limitation):** documented, not tuned on noise |
| 2 | Fan-out missed its own typology | 1-day window: FAN-OUT typology recall 8%, and 0 of 48 schemes reach 8 receivers in a day | Fan-out schemes are spread over ~4 days with ~3 receivers a day | **Fixed:** rolling 4-day window, recall 56% |
| 1 | Fan-out precision looked great at high N | N=20: 67% precision, but all 117 true alerts were 15 bank-70 accounts | The `any` label: an account with ~1,800 payments a day almost always contains some laundering | **Open:** segment high-volume accounts with their own thresholds. Treat "any"-precision with caution. |
