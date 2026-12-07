"""The SQL guard: decide whether a query may run on the warehouse, and rewrite it so it's safe to run.

Text-to-SQL means an LLM writes SQL from a question. That SQL is UNTRUSTED input: the model can be
wrong, and a prompt injection (e.g. text planted in data the agent reads) can make it write an
attack. So every query passes this guard, whoever wrote it (CLAUDE.md rule 6). Design: ADR 0006.

The guard parses the SQL into a tree (sqlglot, T-SQL dialect) and checks the TREE, never the text:
regexes on SQL text are easy to fool with comments, casing and nesting.

1. Exactly one statement, and it's a query (SELECT / UNION / ...). Anything that writes, runs
   procedures or changes settings is refused.
2. Only functions sqlglot knows (COUNT, DATEADD, ROW_NUMBER, ...). Unknown ones (OPENROWSET,
   OPENQUERY, DB_NAME) and the login/system functions are refused. No @variables.
3. Only allowlisted tables in schema `bank`. No other database, no `labels`, no system views.
4. Only the columns the caller's ROLE may see (an L1 analyst doesn't see customer names).
   `SELECT *` is expanded to exactly those columns, so it can't leak hidden ones.
5. A row limit is forced (TOP n); a bigger TOP is lowered.

The warehouse login is read-only and can't see `labels` (ADR 0001): if the guard ever has a hole,
the database still refuses writes. Two independent layers (defense in depth).
"""

from dataclasses import dataclass
from typing import Any

import sqlglot
from pydantic import BaseModel, ConfigDict, Field
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify

from amlens.core.exceptions import SqlGuardError
from amlens.core.security import Role

DIALECT = "tsql"
SCHEMA = "bank"

# What the warehouse has (ADR 0001): table -> column -> type. `labels` is deliberately absent.
WAREHOUSE: dict[str, dict[str, str]] = {
    "transactions": {
        "transaction_id": "BIGINT",
        "ts": "DATETIME2",
        "from_bank": "INT",
        "from_account": "VARCHAR",
        "to_bank": "INT",
        "to_account": "VARCHAR",
        "amount_paid": "DECIMAL(24, 6)",
        "payment_currency": "VARCHAR",
        "amount_received": "DECIMAL(24, 6)",
        "receiving_currency": "VARCHAR",
        "payment_format": "VARCHAR",
        "is_self_transfer": "BIT",
    },
    "accounts": {"bank_id": "INT", "account_number": "VARCHAR", "entity_id": "VARCHAR"},
    "entities": {"entity_id": "VARCHAR", "entity_name": "VARCHAR", "entity_type": "VARCHAR"},
    "banks": {"bank_id": "INT", "bank_name": "VARCHAR"},
    "currencies": {"currency_name": "VARCHAR", "iso_code": "CHAR(3)"},
    "payment_formats": {"payment_format": "VARCHAR"},
}

# (table, column) a role may NOT see. L1 analysts work alerts without customer names (PII).
HIDDEN: dict[Role, frozenset[tuple[str, str]]] = {
    Role.ANALYST: frozenset({("entities", "entity_name")}),
    Role.INVESTIGATOR: frozenset(),
    Role.COMPLIANCE_OFFICER: frozenset(),
}

# Statement types that must never appear anywhere in the tree (writes, DDL, procedures, settings).
_FORBIDDEN = tuple(
    getattr(exp, name)
    for name in [
        "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter", "TruncateTable", "Command",
        "Execute", "Into", "Grant", "Revoke", "Transaction", "Commit", "Rollback", "Set", "Use",
    ]
    if hasattr(exp, name)
)  # fmt: skip
# Known functions that reveal who/where we are: no analyst question needs them.
_SYSTEM_FUNCTIONS = tuple(
    getattr(exp, name)
    for name in ["CurrentUser", "CurrentSchema", "CurrentDatabase", "CurrentCatalog"]
    if hasattr(exp, name)
)


class SqlPolicy(BaseModel):
    """Guard settings. Changing any value means bumping `version`."""

    model_config = ConfigDict(frozen=True)

    version: str = "sql-guard-v1"
    max_rows: int = Field(default=200, ge=1)  # rows returned to the agent; it should aggregate in SQL
    timeout_s: int = Field(default=15, ge=1)  # the warehouse cancels longer queries
    max_sql_chars: int = Field(default=4_000, ge=100)


@dataclass(frozen=True)
class GuardedQuery:
    sql: str  # the rewritten query that will actually run
    tables: tuple[str, ...]  # bank.<table> it reads
    row_limit: int
    role: Role
    policy_version: str


def visible_schema(role: Role) -> dict[str, Any]:
    """{schema: {table: {column: type}}} with only what `role` may see (for the guard and the prompt)."""
    hidden = HIDDEN[role]
    return {
        SCHEMA: {
            table: {col: typ for col, typ in cols.items() if (table, col) not in hidden}
            for table, cols in WAREHOUSE.items()
        }
    }


def check(sql: str, role: Role, policy: SqlPolicy | None = None) -> GuardedQuery:
    """Refuse (SqlGuardError, with a reason) or return the safe, rewritten query."""
    policy = policy or SqlPolicy()
    if len(sql) > policy.max_sql_chars:
        raise SqlGuardError(f"query is longer than {policy.max_sql_chars} characters")
    tree = _parse_one(sql)
    _check_statements(tree)
    _check_functions(tree)
    tables = _check_tables(tree, role)
    tree = _check_columns(tree, role)
    tree = _force_limit(tree, policy.max_rows)
    return GuardedQuery(
        sql=tree.sql(dialect=DIALECT, comments=False),
        tables=tuple(sorted(f"{SCHEMA}.{t}" for t in tables)),
        row_limit=policy.max_rows,
        role=role,
        policy_version=policy.version,
    )


def _parse_one(sql: str) -> exp.Expression:
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except ParseError as e:
        raise SqlGuardError(f"not valid T-SQL: {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise SqlGuardError(f"exactly one statement is allowed, got {len(statements)}")
    if not isinstance(statements[0], exp.Expression):
        raise SqlGuardError("not a SQL statement")
    return statements[0]


def _check_statements(tree: exp.Expression) -> None:
    if not isinstance(tree, exp.Select | exp.SetOperation):
        raise SqlGuardError(f"only SELECT queries are allowed, got {type(tree).__name__.upper()}")
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN):
            raise SqlGuardError(f"{type(node).__name__.upper()} is not allowed in a read-only query")


def _check_functions(tree: exp.Expression) -> None:
    for node in tree.walk():
        if isinstance(node, exp.Anonymous):
            raise SqlGuardError(f"function {node.name.upper()}() is not allowed")
        if isinstance(node, _SYSTEM_FUNCTIONS):
            raise SqlGuardError(f"system function {node.sql(dialect=DIALECT)} is not allowed")
        if isinstance(node, exp.Parameter | exp.Placeholder):
            raise SqlGuardError("variables and parameters (@name, @@name, ?) are not allowed")


def _check_tables(tree: exp.Expression, role: Role) -> set[str]:
    ctes = {cte.alias.lower() for cte in tree.find_all(exp.CTE)}
    allowed = visible_schema(role)[SCHEMA]
    used = set()
    for table in tree.find_all(exp.Table):
        name, schema, database = table.name.lower(), table.db.lower(), table.catalog.lower()
        if not name:
            raise SqlGuardError("table-valued functions are not allowed in FROM")
        if not schema and not database and name in ctes:
            continue  # a WITH ... AS (...) defined in this query
        if database:
            raise SqlGuardError(f"other databases are not allowed ({table.sql(dialect=DIALECT)})")
        if schema not in ("", SCHEMA) or name not in allowed:
            raise SqlGuardError(
                f"table {table.sql(dialect=DIALECT)} is not allowed; "
                f"allowed: {', '.join(f'{SCHEMA}.{t}' for t in sorted(allowed))}"
            )
        used.add(name)
    if not used:
        raise SqlGuardError(f"the query must read at least one {SCHEMA} table")
    return used


def _check_columns(tree: exp.Expression, role: Role) -> exp.Expression:
    """Resolve every column against the ROLE's schema: a hidden or unknown column can't resolve.

    Also expands SELECT * to the visible columns and qualifies table names (bank.<table>).
    """
    try:
        return qualify(
            tree.copy(),
            schema=visible_schema(role),
            db=SCHEMA,
            dialect=DIALECT,
            validate_qualify_columns=True,
        )
    except OptimizeError as e:
        raise SqlGuardError(f"{e} (unknown column, or not visible to role {role.value})") from e


def _force_limit(tree: exp.Expression, max_rows: int) -> exp.Expression:
    """At most `max_rows` rows: lower a bigger TOP, add one if missing."""
    limit = tree.args.get("limit")
    if isinstance(tree, exp.Select) and not tree.args.get("offset") and not isinstance(limit, exp.Fetch):
        if limit is not None:
            value, options = limit.expression, limit.args.get("limit_options")
            plain = isinstance(value, exp.Literal) and value.is_int
            # TOP 50 PERCENT = half the table; WITH TIES can return more rows than asked
            if not plain or (options and (options.args.get("percent") or options.args.get("with_ties"))):
                raise SqlGuardError("TOP must be a plain number of rows (no PERCENT, no WITH TIES)")
            if int(value.name) <= max_rows:
                return tree
        return tree.limit(max_rows, copy=False)
    # UNION / OFFSET...FETCH: wrap it and limit the outside
    assert isinstance(tree, exp.Query)  # _check_statements allows only queries
    return exp.select("*").from_(tree.subquery("limited")).limit(max_rows)
