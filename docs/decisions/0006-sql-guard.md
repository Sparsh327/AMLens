# ADR 0006: The SQL guard for text-to-SQL

- **Status:** accepted
- **Date:** 2026-12-07
- **Code:** `src/amlens/modules/sql_tool/guard.py`, `service.py`, `tests/test_sql_guard.py`, `scripts/run_sql.py`
- **Note:** `docs/notes/04-text-to-sql-guard.ipynb`

## Context
- PRD F4 and CLAUDE.md rule 6: text-to-SQL is read-only. That means SELECT only, parsed and validated, allowlisted tables and columns, a forced LIMIT, a timeout, and a read-only DB user.
- Rule 5: allowlists depend on the role.
- An LLM writes the SQL, so the SQL is untrusted: the model can be wrong, and prompt injection can turn it into an attacker.

## Decision
**Two independent locks.**
1. **The database:** `amlens_reader` has SELECT on schema `bank` only and no access to `labels` (ADR 0001). Verified: `SELECT … FROM labels.transaction_labels` and `DELETE` both fail with permission errors.
2. **The guard,** in code. sqlglot parses the query in the T-SQL dialect, and the guard checks the **tree**:
   - one statement, which must be a query; no write, DDL, EXEC, SELECT INTO or SET anywhere in the tree
   - only functions sqlglot knows; unknown (`OPENROWSET`, `DB_NAME`) and login functions are refused, and so are `@variables`
   - only allowlisted `bank` tables; no other database, schema or system view
   - columns resolved against the **role's** schema (sqlglot's qualifier), with `SELECT *` expanded to the visible columns. L1 analysts can't see `entities.entity_name`.
   - `TOP 200` forced; larger values are lowered; `PERCENT` and `WITH TIES` are refused

**The query that runs is the guard's rewritten SQL,** never the original. That's what makes the `*` expansion and the limit stick.

**Execution:**
- `run_query` uses the read-only login with a 15 s timeout.
- Refusal and timeout messages are written for the LLM ("filter or aggregate more"), so the model can correct itself.
- Every query is logged with role, tables, rows and duration. The append-only audit table comes with F11.

**Versioned:** `SqlPolicy.version = sql-guard-v1`.

## Options considered
- **Regex / keyword blocklist:** bypassed by casing, comments and nesting, and false alarms on names like `dropped_at`. Rejected.
- **Read-only login alone:** doesn't cover per-role columns, row limits or system views. Kept as lock 1, not enough alone.
- **Per-role database views:** the strongest column control, but DBA work per role. Deferred as a possible third lock.
- **Fixed query templates / semantic layer:** the safest option, but no exploration. A later addition for the most common questions.
- **"Tell the model not to"** (prompt rules): not a security control; injection can override it.

## What failed first
- **`TOP 50 PERCENT` passed the first version** and would have returned half of a 5M-row table. sqlglot stores PERCENT and WITH TIES on a `limit_options` node, which the first check didn't look at. The attack suite caught it; both are now refused, with tests.
- **SQL Server finished a 5M × 5M "expensive" join in 1.6 s** (hash join). Only a cross join proved the 15 s timeout (cancelled at 15.9 s).

## Consequences
- **The guard can be too strict** (a rare legitimate function that sqlglot doesn't know gets refused). The text-to-SQL eval will measure the false-refusal rate.
- **A correct but heavy query can still use 15 s of warehouse time.** Rate limits and cost estimation are for later (F13).
- **Every new warehouse table or column is a code change in `WAREHOUSE`.** That's deliberate: nothing becomes queryable by accident.
- **Results can mix currencies** (e.g. `SUM(amount_paid)` across currencies is meaningless). The LLM prompt in part 2 must explain the schema's money columns.
