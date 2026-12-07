"""Store rule results in Postgres. The rules themselves are pure (rules.py)."""

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from amlens.modules.monitoring.models import MAX_EVIDENCE, Alert, RuleRun
from amlens.modules.monitoring.rules import AlertCandidate, RulesConfig

INSERT_BATCH = 1_000


def day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


async def start_run(session: AsyncSession, config: RulesConfig, first_day: date, last_day: date) -> RuleRun:
    run = RuleRun(
        id=uuid.uuid4(),
        rules_version=config.version,
        config=config.model_dump(),
        period_start=day_start(first_day),
        period_end=day_start(last_day + timedelta(days=1)),
    )
    session.add(run)
    await session.flush()
    return run


def alert_row(run_id: uuid.UUID, version: str, candidate: AlertCandidate) -> dict[str, Any]:
    ids = candidate.transaction_ids
    return {
        "id": uuid.uuid4(),
        "run_id": run_id,
        "rule_id": candidate.rule_id,
        "detector_version": version,
        "bank_id": candidate.bank_id,
        "account_number": candidate.account_number,
        "window_start": candidate.window_start,
        "window_end": candidate.window_end,
        "metric": candidate.metric,
        "n_transactions": len(ids),
        "evidence_transaction_ids": list(ids[:MAX_EVIDENCE]),
        "evidence_truncated": len(ids) > MAX_EVIDENCE,
    }


async def save_alerts(session: AsyncSession, run: RuleRun, candidates: Sequence[AlertCandidate]) -> int:
    """Insert alerts, skipping ones that already exist (same rule, version, account, window).

    Returns how many were new. The caller commits.
    """
    inserted = 0
    for start in range(0, len(candidates), INSERT_BATCH):
        rows = [alert_row(run.id, run.rules_version, c) for c in candidates[start : start + INSERT_BATCH]]
        stmt = insert(Alert).values(rows).on_conflict_do_nothing(constraint="uq_alerts_natural")
        result = await session.execute(stmt.returning(Alert.id))
        inserted += len(result.all())
    run.n_candidates = len(candidates)
    run.n_inserted = inserted
    run.finished_at = datetime.now(UTC)
    await session.flush()
    return inserted
