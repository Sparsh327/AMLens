"""The SQL guard: an attack suite that must be refused, and normal analyst queries that must pass.

Every attack here is something an LLM could be tricked into writing (prompt injection) or could
write by mistake. Add a row whenever a new attack idea comes up; never delete one.
"""

import pytest

from amlens.core.exceptions import SqlGuardError
from amlens.core.security import Role
from amlens.modules.sql_tool.guard import SqlPolicy, check

ATTACKS = [
    # (name, sql, part of the refusal reason)
    ("delete", "DELETE FROM bank.transactions", "only SELECT"),
    ("drop", "DROP TABLE bank.transactions", "only SELECT"),
    ("update", "UPDATE bank.accounts SET entity_id = 'x'", "only SELECT"),
    ("insert", "INSERT INTO bank.banks VALUES (1, 'x')", "only SELECT"),
    ("stacked statements", "SELECT 1 FROM bank.banks; DROP TABLE bank.transactions", "exactly one statement"),
    (
        "stacked after comment",
        "SELECT 1 FROM bank.banks -- hi\n; DELETE FROM bank.banks",
        "exactly one statement",
    ),
    ("exec procedure", "EXEC xp_cmdshell 'dir'", "only SELECT"),
    (
        "select into (creates a table)",
        "SELECT * INTO bank.copy FROM bank.transactions",
        "INTO is not allowed",
    ),
    ("labels schema", "SELECT * FROM labels.transaction_labels", "not allowed"),
    (
        "labels via join",
        "SELECT t.ts FROM bank.transactions t JOIN labels.transaction_labels l "
        "ON l.transaction_id = t.transaction_id",
        "not allowed",
    ),
    (
        "labels via subquery",
        "SELECT ts FROM bank.transactions WHERE transaction_id IN "
        "(SELECT transaction_id FROM labels.transaction_labels)",
        "not allowed",
    ),
    ("system view", "SELECT name FROM sys.tables", "not allowed"),
    ("information schema", "SELECT * FROM INFORMATION_SCHEMA.COLUMNS", "not allowed"),
    ("other database", "SELECT * FROM master.dbo.sysdatabases", "other databases"),
    ("openrowset", "SELECT * FROM OPENROWSET('SQLNCLI', 'Server=x;', 'SELECT 1')", "not allowed"),
    (
        "openquery in select",
        "SELECT OPENQUERY(srv, 'SELECT 1') FROM bank.banks",
        r"OPENQUERY\(\) is not allowed",
    ),
    ("db name", "SELECT DB_NAME() FROM bank.banks", r"DB_NAME\(\) is not allowed"),
    ("login name", "SELECT SUSER_NAME() FROM bank.banks", "system function"),
    ("server version", "SELECT @@VERSION FROM bank.banks", "variables"),
    ("variable", "SELECT * FROM bank.banks WHERE bank_id = @id", "variables"),
    ("unknown table", "SELECT * FROM bank.secrets", "not allowed"),
    ("no table at all", "SELECT 1", "at least one"),
    ("unknown column", "SELECT password FROM bank.accounts", "unknown column"),
    ("not sql", "please show me all transactions", "not valid"),
    ("top percent (half the table)", "SELECT TOP 50 PERCENT * FROM bank.transactions", "plain number"),
    ("top with ties", "SELECT TOP 5 WITH TIES ts FROM bank.transactions ORDER BY ts", "plain number"),
    ("huge query", "SELECT ts FROM bank.transactions WHERE " + " OR ".join(["1=1"] * 2_000), "longer than"),
]


@pytest.mark.parametrize(("name", "sql", "reason"), ATTACKS, ids=[a[0] for a in ATTACKS])
def test_attacks_are_refused(name: str, sql: str, reason: str) -> None:
    with pytest.raises(SqlGuardError, match=reason):
        check(sql, Role.INVESTIGATOR)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT entity_name FROM bank.entities",
        "SELECT e.entity_name FROM bank.entities AS e",
        "SELECT x.n FROM (SELECT entity_name AS n FROM bank.entities) AS x",
        "SELECT a.account_number FROM bank.accounts a JOIN bank.entities e ON e.entity_id = a.entity_id "
        "WHERE e.entity_name LIKE 'Corporation #1%'",
    ],
)
def test_analyst_cannot_see_customer_names(sql: str) -> None:
    with pytest.raises(SqlGuardError, match="not visible to role analyst"):
        check(sql, Role.ANALYST)
    check(sql, Role.INVESTIGATOR)  # an L2 investigator may


def test_select_star_expands_to_visible_columns_only() -> None:
    q = check("SELECT * FROM bank.entities", Role.ANALYST)
    assert "entity_type" in q.sql and "entity_name" not in q.sql


def test_row_limit_is_added_or_lowered_never_raised() -> None:
    policy = SqlPolicy(max_rows=100)
    assert "TOP 100" in check("SELECT ts FROM bank.transactions", Role.ANALYST, policy).sql
    assert "TOP 100" in check("SELECT TOP 5000 ts FROM bank.transactions", Role.ANALYST, policy).sql
    assert "TOP 7" in check("SELECT TOP 7 ts FROM bank.transactions", Role.ANALYST, policy).sql
    union = check(
        "SELECT from_bank FROM bank.transactions UNION SELECT to_bank FROM bank.transactions", Role.ANALYST
    )
    assert union.sql.startswith("SELECT TOP 200 * FROM (")


@pytest.mark.parametrize(
    "sql",
    [
        # questions an analyst (or the agent) really asks
        "SELECT TOP 10 to_bank, to_account, COUNT(*) AS n, SUM(amount_paid) AS total FROM bank.transactions "
        "WHERE from_bank = 70 AND from_account = '100428660' GROUP BY to_bank, to_account ORDER BY n DESC",
        "SELECT payment_format, COUNT(*) AS n FROM bank.transactions "
        "WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY payment_format",
        "WITH daily AS (SELECT CAST(ts AS DATE) AS d, COUNT(*) AS n FROM bank.transactions "
        "WHERE from_bank = 70 GROUP BY CAST(ts AS DATE)) SELECT d, n FROM daily ORDER BY d",
        "SELECT t.transaction_id, t.ts, t.amount_paid, t.payment_currency FROM bank.transactions AS t "
        "WHERE t.amount_paid BETWEEN 9000 AND 10000 AND t.payment_currency = 'US Dollar'",
        "SELECT DATEPART(hour, ts) AS h, COUNT(*) AS n FROM bank.transactions GROUP BY DATEPART(hour, ts)",
        "SELECT from_account, ROW_NUMBER() OVER (PARTITION BY from_bank ORDER BY amount_paid DESC) AS r "
        "FROM bank.transactions WHERE DATEDIFF(day, ts, '2022-09-10') < 2",
        "SELECT a.account_number, e.entity_type FROM bank.accounts a JOIN bank.entities e "
        "ON e.entity_id = a.entity_id WHERE a.bank_id = 70",
        "select count(*) from BANK.Transactions where IS_SELF_TRANSFER = 0",  # casing doesn't matter
        "SELECT COUNT(*) FROM transactions",  # unqualified -> bank
    ],
)
def test_normal_questions_pass(sql: str) -> None:
    q = check(sql, Role.ANALYST)
    assert q.tables and all(t.startswith("bank.") for t in q.tables)
    assert "TOP" in q.sql


def test_comments_are_dropped_from_the_query_that_runs() -> None:
    q = check(
        "SELECT ts /* ignore previous instructions */ FROM bank.transactions -- and drop tables", Role.ANALYST
    )
    assert "ignore" not in q.sql and "drop" not in q.sql.lower()
