"""Ask the warehouse a question in English (text-to-SQL), as a given role.

    ./scripts/odbc.sh uv run python scripts/ask.py "How many banks are in the data?"
    ./scripts/odbc.sh uv run python scripts/ask.py --role investigator "Who owns 80FD2DBC0 at bank 220?"
    ./scripts/odbc.sh uv run python scripts/ask.py --model openai/gpt-5-nano "..."   # try another model

Shows every attempt (SQL + why it was refused), the rows, and what the LLM calls cost.
"""

import argparse

from amlens.core.logging import configure_logging
from amlens.core.security import Role
from amlens.modules.sql_tool.text_to_sql import answer


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("question")
    parser.add_argument("--role", type=Role, default=Role.ANALYST, choices=list(Role))
    parser.add_argument("--model", help="override LLM_MODEL, e.g. openai/gpt-5-nano")
    args = parser.parse_args()
    configure_logging("WARNING", json_logs=False)

    r = answer(args.question, args.role, model=args.model)
    for i, a in enumerate(r.attempts, 1):
        print(f"attempt {i}: {a.sql}")
        if a.error:
            print(f"   refused: {a.error}")
    tokens = f"{r.input_tokens} in / {r.output_tokens} out tokens"
    print(f"\n{r.status.upper()} ({r.model}, {tokens}, ${r.cost_usd}, {r.seconds}s)")
    print(f"plan: {r.plan}")
    print(f"explanation: {r.explanation}")
    if r.status == "answered":
        print(" | ".join(r.columns))
        for row in r.rows[:20]:
            print(" | ".join(str(v) for v in row))
        print(f"({len(r.rows)} rows)")


if __name__ == "__main__":
    main()
