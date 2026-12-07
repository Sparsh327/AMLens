# CI sample (synthetic)

A small, fixed slice of **IBM AMLworld HI-Small**, a synthetic dataset from IBM Research (Altman et al., NeurIPS 2023, Kaggle `ealtman2019/ibm-transactions-for-anti-money-laundering-aml`). No real bank data.

- **License:** the data is shared under the dataset's license, reported as CDLA-Sharing-1.0. Check the Kaggle page before reusing it.
- **Built by:** `scripts/make_ci_sample.py` (seed 42). Don't edit by hand.
- **Used by:** `evals/ci_gate.py` (the CI eval gate) and `tests/test_features_golden.py`.

| File | What |
|---|---|
| `accounts.parquet` | 1,200 sampled accounts (`bank:account`): 600 that sent laundering on Sep 1–10 + 600 normal senders, each with ≤ 300 payments |
| `transactions.parquet` | Every non-self payment sent or received by those accounts, Sep 1–12, with `is_laundering` and `typology` labels |
| `features-v1.parquet` | features-v1 for the sampled senders, Sep 1–10: the frozen snapshot |

**Not representative:** busy accounts (the bank-70 hubs) are left out, and half the accounts are launderers. Use it to catch code regressions only, never to quote results.
