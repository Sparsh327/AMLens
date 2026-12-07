"""Read transactions from the MS SQL warehouse for the risk scorer.

Same READ-ONLY login as the rules engine (ADR 0001): scoring never writes to the warehouse and
can't see labels. One difference from the rules query: features need `payment_format`
(share_ach is the strongest feature, notebook 04).
"""

from datetime import datetime
from typing import Any

import pandas as pd

from amlens.core.config import Settings
from amlens.modules.monitoring.warehouse import FETCH_BATCH, reader_connection
from amlens.modules.scoring.features import TX_COLUMNS

# Amounts are CAST to FLOAT: features only add, compare and divide them (fx.py, CLAUDE.md §5).
SELECT_TRANSACTIONS = """
SELECT transaction_id, ts, from_bank, from_account, to_bank, to_account,
       CAST(amount_paid AS FLOAT) AS amount_paid, payment_currency, receiving_currency, payment_format
FROM bank.transactions
WHERE ts >= ? AND ts < ? AND is_self_transfer = 0
"""


def load_transactions(settings: Settings, start: datetime, end: datetime) -> pd.DataFrame:
    """All non-self transactions with start <= ts < end (naive UTC, like the warehouse)."""
    conn = reader_connection(settings)
    try:
        cur = conn.cursor()
        cur.execute(SELECT_TRANSACTIONS, start, end)
        rows: list[Any] = []
        while batch := cur.fetchmany(FETCH_BATCH):
            rows.extend(tuple(row) for row in batch)
    finally:
        conn.close()
    return pd.DataFrame.from_records(rows, columns=list(TX_COLUMNS))
