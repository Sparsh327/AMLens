"""Run the monitoring rules over a date range and store the alerts in Postgres.

    ./scripts/odbc.sh uv run python scripts/run_rules.py --start 2022-09-01 --end 2022-09-10

Reads the warehouse with the read-only login, runs the pure rules (modules/monitoring/rules.py),
writes rule_runs + alerts. Re-running the same range adds no duplicates.
"""

import argparse
import asyncio
import time
from collections import Counter
from datetime import date, timedelta

from amlens.core.config import get_settings
from amlens.core.db import dispose_engine, get_engine
from amlens.modules.monitoring import rules, service, warehouse


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="first day (YYYY-MM-DD)")
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="last day, inclusive")
    return parser.parse_args()


async def store(
    config: rules.RulesConfig, first: date, last: date, alerts: list[rules.AlertCandidate]
) -> int:
    from sqlalchemy.ext.asyncio import AsyncSession

    async with AsyncSession(get_engine(), expire_on_commit=False) as session:
        run = await service.start_run(session, config, first, last)
        inserted = await service.save_alerts(session, run, alerts)
        await session.commit()
        print(f"run {run.id}: {len(alerts):,} alerts, {inserted:,} new")
    await dispose_engine()
    return inserted


def main() -> None:
    args = parse_args()
    settings = get_settings()
    config = rules.RulesConfig()

    # Fan-out needs earlier days (rolling window); pass-through needs the hours after the end.
    load_from = service.day_start(args.start - timedelta(days=rules.lookback_days(config)))
    load_to = service.day_start(args.end + timedelta(days=1)) + timedelta(hours=rules.lookahead_hours(config))

    t0 = time.perf_counter()
    tx = warehouse.load_transactions(settings, load_from.replace(tzinfo=None), load_to.replace(tzinfo=None))
    print(f"loaded {len(tx):,} transactions in {time.perf_counter() - t0:.0f}s")

    t0 = time.perf_counter()
    alerts = rules.run_rules(tx, config, args.start, args.end)
    counts = Counter(a.rule_id for a in alerts)
    print(f"rules {config.version} in {time.perf_counter() - t0:.0f}s: {dict(sorted(counts.items()))}")

    asyncio.run(store(config, args.start, args.end, alerts))


if __name__ == "__main__":
    main()
