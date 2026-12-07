"""Score the alert queue: risk score + top reasons on every alert, plus the model's own alerts.

    ./scripts/odbc.sh uv run python scripts/score_alerts.py --start 2022-09-01 --end 2022-09-10
    ./scripts/odbc.sh uv run python scripts/score_alerts.py --start ... --end ... \
        --model models:/amlens-scorer/1     # pin a version instead of the champion

Run it after scripts/run_rules.py for the same days. Steps:
1. Load the production model from MLflow (default: the version a human aliased `champion`).
2. Read transactions with the READ-ONLY login and build features-v1 (no labels anywhere here).
3. Add model alerts (M1_RISK_SCORE): the top N account-days a day that no rule alert covers.
4. Put a risk score + top reasons (SHAP) on every alert whose window touches the period.
5. Record the run in score_runs. Re-running the same period with the same model adds no duplicates.

Scores set priority only. Nothing is closed or escalated here (CLAUDE.md rule 1).
"""

import argparse
import asyncio
import time
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession

from amlens.core.config import get_settings
from amlens.core.db import dispose_engine, get_engine
from amlens.modules.monitoring import rules
from amlens.modules.scoring import features, queue, scorer, service, warehouse


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="first day (YYYY-MM-DD)")
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="last day, inclusive")
    parser.add_argument("--model", help="MLflow model URI (default: settings.scorer_model_uri)")
    return parser.parse_args()


def at(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time())  # the warehouse stores naive UTC


async def store(
    loaded: service.LoadedModel,
    config: queue.QueueConfig,
    first: date,
    last: date,
    table: pd.DataFrame,
    scores: pd.Series,
    sent: pd.DataFrame,
) -> None:
    async with AsyncSession(get_engine(), expire_on_commit=False) as session:
        run = await service.start_run(session, loaded, config, first, last)

        existing = await service.load_alerts(session, first, last)
        rule_alerts = existing[existing["rule_id"] != queue.MODEL_RULE_ID]  # M1 alerts never block M1 alerts
        days = scores.index.get_level_values("day")
        in_period = scores[(days >= pd.Timestamp(first)) & (days <= pd.Timestamp(last))]
        picked = queue.pick_model_alerts(
            in_period, queue.covered_account_days(rule_alerts), config.model_alerts_per_day
        )
        inserted = await service.save_model_alerts(session, service.model_alert_rows(run, picked, sent))

        alerts = await service.load_alerts(session, first, last)
        rows = service.score_rows(run, alerts, scores, table, loaded.model, config.n_reasons)
        await service.save_scores(session, rows)
        await service.finish_run(session, run, rows, inserted)
        await session.commit()
        print(
            f"score run {run.id}: {loaded.name} v{loaded.version} ({loaded.scorer_version}); "
            f"{inserted:,} new model alerts; {run.n_alerts_scored:,} alerts scored, "
            f"{run.n_alerts_unscored:,} without a score (the account sent nothing in the window)"
        )
    await dispose_engine()


def main() -> None:
    args = parse_args()
    settings, config = get_settings(), queue.QueueConfig()
    loaded = service.load_model(settings, args.model or settings.scorer_model_uri)

    # A rule alert's window can start up to (fan-out window - 1) days before the period: score those
    # days too, so an alert's score is the max over its WHOLE window, whatever range we run.
    feature_first = args.start - timedelta(days=rules.lookback_days(rules.RulesConfig()))
    t0 = time.perf_counter()
    tx = warehouse.load_transactions(
        settings, at(feature_first - timedelta(days=features.HISTORY_DAYS)), at(args.end + timedelta(days=1))
    )
    table = features.build_features(tx, feature_first, args.end)
    scores = scorer.predict(loaded.model, table)
    sent = features.prepare(tx)[["sender", "day", "transaction_id"]]
    print(
        f"{len(tx):,} transactions -> {len(table):,} account-days scored in {time.perf_counter() - t0:.0f}s"
    )

    asyncio.run(store(loaded, config, args.start, args.end, table, scores, sent))


if __name__ == "__main__":
    main()
