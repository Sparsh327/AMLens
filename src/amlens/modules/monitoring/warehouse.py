"""Read transactions from the MS SQL warehouse for the rules engine.

Uses the READ-ONLY login (SELECT on schema `bank` only, ADR 0001): the rules engine never
needs to write to the warehouse or see labels, so it can't.
"""

from datetime import datetime
from typing import Any

import pandas as pd
import pyodbc

from amlens.core.config import Settings
from amlens.modules.monitoring.rules import TX_COLUMNS

FETCH_BATCH = 100_000

# Amounts are CAST to FLOAT here on purpose: the rules only compare and divide them, and
# float columns are ~10x faster in pandas than Decimal objects. Alerts never store amounts.
SELECT_TRANSACTIONS = """
SELECT transaction_id, ts, from_bank, from_account, to_bank, to_account,
       CAST(amount_paid AS FLOAT) AS amount_paid, payment_currency,
       CAST(amount_received AS FLOAT) AS amount_received, receiving_currency
FROM bank.transactions
WHERE ts >= ? AND ts < ? AND is_self_transfer = 0
"""


def reader_connection(settings: Settings) -> pyodbc.Connection:
    conn_str = settings.mssql_conn_str(
        settings.mssql_warehouse_db, settings.mssql_reader_user, settings.mssql_reader_password
    )
    return pyodbc.connect(conn_str, readonly=True, timeout=10)


def load_transactions(settings: Settings, start: datetime, end: datetime) -> pd.DataFrame:
    """All non-self transactions with start <= ts < end (naive UTC, like the warehouse)."""
    conn = reader_connection(settings)
    try:
        cur = conn.cursor()
        cur.execute(SELECT_TRANSACTIONS, start, end)
        chunks: list[list[Any]] = []
        while batch := cur.fetchmany(FETCH_BATCH):
            chunks.append([tuple(row) for row in batch])
    finally:
        conn.close()
    rows = [row for chunk in chunks for row in chunk]
    return pd.DataFrame.from_records(rows, columns=list(TX_COLUMNS))
