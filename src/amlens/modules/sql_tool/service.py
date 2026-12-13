"""Run a guarded query on the warehouse: read-only login, timeout, row cap, logged.

Every query goes through guard.check() first; nothing else in AMLens runs SQL written by an LLM.
"""

import time
from dataclasses import dataclass
from typing import Any

import pyodbc

from amlens.core.config import Settings
from amlens.core.exceptions import DatabaseUnavailableError, SqlExecutionError
from amlens.core.logging import get_logger
from amlens.core.security import Role
from amlens.modules.monitoring.warehouse import reader_connection
from amlens.modules.sql_tool.guard import GuardedQuery, SqlPolicy, check

log = get_logger(__name__)
_ODBC_PREFIX = "[Microsoft][ODBC Driver 18 for SQL Server][SQL Server]"


@dataclass(frozen=True)
class QueryResult:
    query: GuardedQuery
    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]  # amounts stay Decimal, times stay datetime
    seconds: float

    @property
    def hit_row_limit(self) -> bool:
        """True if there may be more rows than returned: the caller should aggregate or filter more."""
        return len(self.rows) >= self.query.row_limit


def run_query(settings: Settings, sql: str, role: Role, policy: SqlPolicy | None = None) -> QueryResult:
    """Guard, then run. Raises SqlGuardError (refused) or SqlExecutionError (the warehouse said no)."""
    policy = policy or SqlPolicy()
    query = check(sql, role, policy)
    t0 = time.perf_counter()
    try:
        conn = reader_connection(settings)  # SELECT on schema `bank` only (ADR 0001)
    except pyodbc.Error as e:
        # Not the query's fault, so NOT a SqlExecutionError: it must never go back to the LLM to "fix"
        raise DatabaseUnavailableError(f"the warehouse could not be reached: {e}") from e
    conn.timeout = policy.timeout_s  # per-query timeout, enforced by the driver
    try:
        cur = conn.cursor()
        cur.execute(query.sql)
        columns = tuple(c[0] for c in cur.description)
        rows = [tuple(r) for r in cur.fetchmany(query.row_limit)]
    except pyodbc.Error as e:
        message = str(e.args[-1]).replace(_ODBC_PREFIX, "") if e.args else str(e)
        if e.args and e.args[0] == "HYT00":
            message = (
                f"the query took longer than {policy.timeout_s}s and was cancelled; filter or aggregate more"
            )
        log.warning("sql_query_failed", role=role.value, tables=query.tables, error=message)
        raise SqlExecutionError(message) from e
    finally:
        conn.close()
    seconds = round(time.perf_counter() - t0, 3)
    log.info(
        "sql_query",
        role=role.value,
        policy=policy.version,
        tables=query.tables,
        rows=len(rows),
        seconds=seconds,
        sql=query.sql,
    )
    return QueryResult(query, columns, rows, seconds)
