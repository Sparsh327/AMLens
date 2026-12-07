"""Try a query through the SQL guard, as a given role. Useful to see what gets refused, and why.

    ./scripts/odbc.sh uv run python scripts/run_sql.py "SELECT TOP 5 * FROM bank.entities"
    ./scripts/odbc.sh uv run python scripts/run_sql.py --role investigator "SELECT TOP 5 * FROM bank.entities"
    ./scripts/odbc.sh uv run python scripts/run_sql.py --check-only "DROP TABLE bank.transactions"

Prints the rewritten query that actually runs, then the rows (or the refusal reason).
"""

import argparse
import sys

from amlens.core.config import get_settings
from amlens.core.exceptions import SqlExecutionError, SqlGuardError
from amlens.core.logging import configure_logging
from amlens.core.security import Role
from amlens.modules.sql_tool import guard, service


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("sql")
    parser.add_argument("--role", type=Role, default=Role.ANALYST, choices=list(Role))
    parser.add_argument("--check-only", action="store_true", help="run the guard only, not the query")
    args = parser.parse_args()
    configure_logging("WARNING", json_logs=False)

    try:
        if args.check_only:
            print(f"ALLOWED as {args.role.value}. Would run:\n  {guard.check(args.sql, args.role).sql}")
            return
        result = service.run_query(get_settings(), args.sql, args.role)
    except SqlGuardError as e:
        sys.exit(f"REFUSED by the guard: {e}")
    except SqlExecutionError as e:
        sys.exit(f"REFUSED by the warehouse: {e}")

    print(f"ran as {args.role.value} in {result.seconds}s:\n  {result.query.sql}\n")
    print(" | ".join(result.columns))
    for row in result.rows[:20]:
        print(" | ".join(str(v) for v in row))
    more = " (row limit hit: there may be more)" if result.hit_row_limit else ""
    print(f"\n{len(result.rows)} rows{more}")


if __name__ == "__main__":
    main()
