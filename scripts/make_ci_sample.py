"""Build the small, fixed data sample the CI eval gate runs on (evals/ci_gate.py).

    ./scripts/odbc.sh uv run python scripts/make_ci_sample.py

CI has no warehouse, so a sample is committed to the repo (data/golden/ci_sample/, ~2 MB):
- Accounts: a seeded random set of senders of laundering on Sep 1-10, and as many normal senders.
  Accounts with more than MAX_TX payments (sent + received) are left out to keep the file small:
  that drops the bank-70 hubs, so the sample is easier than the real data.
- Transactions: EVERY non-self payment sent or received by a sampled account, Sep 1-12
  (+2 days: the pass-through rule looks 48 h ahead). So the features and rule alerts of the sampled
  accounts are exactly what they are on the full data.
- Labels: is_laundering + typology per transaction (admin login: evals may see labels).

The gate's numbers are therefore NOT the headline numbers: it only catches code regressions.
Re-running gives the same sample (seeded); never change it silently, the gate thresholds depend on it.
"""

import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pyodbc

from amlens.core.config import get_settings

OUT = Path(__file__).resolve().parents[1] / "data" / "golden" / "ci_sample"
SEED = 42
N_LAUNDERING_ACCOUNTS = 600
N_NORMAL_ACCOUNTS = 600
MAX_TX = 300
SCORED = (datetime(2022, 9, 1), datetime(2022, 9, 11))  # [Sep 1, Sep 11): the days that get labels/alerts
LOADED_END = datetime(2022, 9, 13)  # + the 48 h pass-through look-ahead

SELECT = """
SELECT t.transaction_id, t.ts, t.from_bank, t.from_account, t.to_bank, t.to_account,
       CAST(t.amount_paid AS FLOAT) AS amount_paid, t.payment_currency,
       CAST(t.amount_received AS FLOAT) AS amount_received, t.receiving_currency, t.payment_format,
       l.is_laundering,
       (SELECT TOP 1 a.typology FROM labels.transaction_attempts AS ta
        JOIN labels.laundering_attempts AS a ON a.attempt_id = ta.attempt_id
        WHERE ta.transaction_id = t.transaction_id ORDER BY a.attempt_id) AS typology
FROM bank.transactions AS t
JOIN labels.transaction_labels AS l ON l.transaction_id = t.transaction_id
WHERE t.ts >= ? AND t.ts < ? AND t.is_self_transfer = 0
"""
COLUMNS = [
    "transaction_id", "ts", "from_bank", "from_account", "to_bank", "to_account", "amount_paid",
    "payment_currency", "amount_received", "receiving_currency", "payment_format",
    "is_laundering", "typology",
]  # fmt: skip


def main() -> None:
    settings = get_settings()
    t0 = time.perf_counter()
    conn = pyodbc.connect(settings.mssql_conn_str(settings.mssql_warehouse_db), readonly=True, timeout=10)
    try:
        cur = conn.cursor()
        cur.execute(SELECT, SCORED[0], LOADED_END)
        tx = pd.DataFrame.from_records([tuple(r) for r in cur.fetchall()], columns=COLUMNS)
    finally:
        conn.close()
    print(f"loaded {len(tx):,} transactions in {time.perf_counter() - t0:.0f}s")

    tx["sender"] = tx["from_bank"].astype(str) + ":" + tx["from_account"]
    tx["receiver"] = tx["to_bank"].astype(str) + ":" + tx["to_account"]
    scored = tx[tx["ts"] < SCORED[1]]
    activity = pd.concat([scored["sender"], scored["receiver"]]).value_counts()
    small = set(activity[activity <= MAX_TX].index)

    rng = np.random.default_rng(SEED)
    launderers = sorted(set(scored.loc[scored["is_laundering"] == 1, "sender"]) & small)
    normal = sorted(set(scored["sender"]) & small - set(launderers))
    picked = set(rng.choice(launderers, size=min(N_LAUNDERING_ACCOUNTS, len(launderers)), replace=False))
    picked |= set(rng.choice(normal, size=N_NORMAL_ACCOUNTS, replace=False))

    sample = tx[tx["sender"].isin(picked) | tx["receiver"].isin(picked)].drop(columns=["sender", "receiver"])
    sample = sample.sort_values(["ts", "transaction_id"]).reset_index(drop=True)
    OUT.mkdir(parents=True, exist_ok=True)
    sample.to_parquet(OUT / "transactions.parquet", index=False)
    pd.DataFrame({"account": sorted(picked)}).to_parquet(OUT / "accounts.parquet", index=False)
    size = sum(p.stat().st_size for p in OUT.glob("*.parquet")) / 1e6
    print(
        f"{len(picked):,} accounts ({len(launderers):,} laundering senders available), "
        f"{len(sample):,} transactions, {int(sample['is_laundering'].sum()):,} laundering, "
        f"{size:.1f} MB -> {OUT}"
    )


if __name__ == "__main__":
    main()
