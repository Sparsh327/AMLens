"""Put scores on the alert queue: load the production model, add model alerts, score every alert.

The pure logic is in queue.py and reasons.py (shared with the eval). This file does the I/O:
the MLflow registry and the Postgres `alerts` / `score_runs` tables.

Dependency direction: scoring -> monitoring (it writes risk columns on monitoring's alerts and
adds M1 alerts). Monitoring never imports scoring.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from amlens.core.config import Settings
from amlens.core.exceptions import ScoringError
from amlens.modules.monitoring.models import MAX_EVIDENCE, Alert
from amlens.modules.scoring import queue, reasons
from amlens.modules.scoring.features import FEATURES_VERSION
from amlens.modules.scoring.models import ScoreRun

_URI = re.compile(r"^models:/(?P<name>[^/@]+)(?:/(?P<version>\d+)|@(?P<alias>[\w-]+))$")
BATCH = 1_000


@dataclass(frozen=True)
class LoadedModel:
    model: Any  # xgboost.XGBClassifier
    uri: str
    name: str
    version: str  # registry version, e.g. "1"
    scorer_version: str  # ScorerConfig.version it was trained with, e.g. "scorer-v1"
    mlflow_run_id: str


def load_model(settings: Settings, uri: str) -> LoadedModel:
    """Load `models:/<name>/<version>` or `models:/<name>@<alias>` from the MLflow registry.

    The alias `champion` is set by a human in the MLflow UI (ADR 0003): if nobody has promoted a
    version, this fails clearly instead of silently using the newest one. It also refuses a
    model trained on different features than this code builds (training/serving skew).
    """
    import mlflow  # imported here: the API and the unit tests don't need MLflow

    match = _URI.match(uri)
    if not match:
        raise ScoringError(
            f"model URI must be models:/<name>/<version> or models:/<name>@<alias>, got {uri!r}"
        )
    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
    client = mlflow.MlflowClient()
    name = match["name"]
    try:
        if match["alias"]:
            mv = client.get_model_version_by_alias(name, match["alias"])
        else:
            mv = client.get_model_version(name, match["version"])
    except mlflow.exceptions.MlflowException as e:
        raise ScoringError(
            f"{uri} is not in the MLflow registry. A human promotes a version by giving it the "
            f"alias 'champion' in the MLflow UI; or pin one with models:/{name}/<version>."
        ) from e
    if not mv.run_id:
        raise ScoringError(f"{name} version {mv.version} has no training run: can't check its features")
    params = client.get_run(mv.run_id).data.params
    if params.get("features_version") != FEATURES_VERSION:
        raise ScoringError(
            f"{name} version {mv.version} was trained on {params.get('features_version')}, "
            f"but this code builds {FEATURES_VERSION}"
        )
    model = mlflow.xgboost.load_model(f"models:/{name}/{mv.version}")
    return LoadedModel(model, uri, name, str(mv.version), params["version"], mv.run_id)


def day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


async def start_run(
    session: AsyncSession, loaded: LoadedModel, config: queue.QueueConfig, first: date, last: date
) -> ScoreRun:
    run = ScoreRun(
        id=uuid.uuid4(),
        scorer_version=loaded.scorer_version,
        features_version=FEATURES_VERSION,
        model_name=loaded.name,
        model_version=loaded.version,
        mlflow_run_id=loaded.mlflow_run_id,
        queue_config=config.model_dump(),
        period_start=day_start(first),
        period_end=day_start(last + timedelta(days=1)),
    )
    session.add(run)
    await session.flush()
    return run


async def load_alerts(session: AsyncSession, first: date, last: date) -> pd.DataFrame:
    """Every alert whose window touches [first, last] (rule and model alerts)."""
    stmt = select(
        Alert.id.label("alert_id"),
        Alert.rule_id,
        Alert.bank_id,
        Alert.account_number,
        Alert.window_start,
        Alert.window_end,
    ).where(Alert.window_start < day_start(last + timedelta(days=1)), Alert.window_end > day_start(first))
    rows = (await session.execute(stmt)).all()
    return pd.DataFrame(rows, columns=["alert_id", "rule_id", *queue.ALERT_COLUMNS[1:]])


def model_alert_rows(run: ScoreRun, picked: pd.Series, sent: pd.DataFrame) -> list[dict[str, Any]]:
    """M1 alerts for the picked (sender, day)s. Evidence = every payment the account sent that day.

    sent: features.prepare() output (columns sender, day, transaction_id).
    """
    mine = sent.set_index(["sender", "day"]).loc[lambda d: d.index.isin(picked.index), "transaction_id"]
    evidence = mine.groupby(level=[0, 1]).agg(lambda s: sorted(int(t) for t in s))
    rows = []
    senders, days = picked.index.get_level_values("sender"), picked.index.get_level_values("day")
    for sender, day, score in zip(senders, days, picked.to_numpy(), strict=True):
        bank, account = str(sender).split(":", 1)
        ids = evidence.get((sender, day), [])
        start = day_start(pd.Timestamp(day).date())
        rows.append(
            {
                "id": uuid.uuid4(),
                "run_id": None,  # not raised by a rules run
                "score_run_id": run.id,
                "rule_id": queue.MODEL_RULE_ID,
                "detector_version": run.scorer_version,
                "bank_id": int(bank),
                "account_number": account,
                "window_start": start,
                "window_end": start + timedelta(days=1),
                "metric": round(float(score), 6),  # the risk score that put it in the top N
                "n_transactions": len(ids),
                "evidence_transaction_ids": ids[:MAX_EVIDENCE],
                "evidence_truncated": len(ids) > MAX_EVIDENCE,
            }
        )
    return rows


async def save_model_alerts(session: AsyncSession, rows: Sequence[dict[str, Any]]) -> int:
    """Insert M1 alerts; re-runs with the same model add nothing (uq_alerts_natural)."""
    inserted = 0
    for i in range(0, len(rows), BATCH):
        stmt = (
            insert(Alert)
            .values(list(rows[i : i + BATCH]))
            .on_conflict_do_nothing(constraint="uq_alerts_natural")
        )
        inserted += len((await session.execute(stmt.returning(Alert.id))).all())
    return inserted


def score_rows(
    run: ScoreRun, alerts: pd.DataFrame, scores: pd.Series, table: pd.DataFrame, model: Any, n_reasons: int
) -> list[dict[str, Any]]:
    """risk_score / risk_day / risk_reasons for every alert (None when the account sent nothing)."""
    scored = queue.score_alerts(alerts, scores)
    keys = pd.MultiIndex.from_arrays(
        [queue.account_key(alerts["bank_id"], alerts["account_number"]), scored["risk_day"]],
        names=["sender", "day"],
    )
    has_score = scored["risk_score"].notna().to_numpy()
    unique = keys[has_score].unique()
    why = dict(zip(unique, reasons.top_reasons(model, table.loc[unique], n_reasons), strict=True))
    return [
        {
            "id": alert_id,
            "score_run_id": run.id,
            "risk_score": round(float(score), 6) if ok else None,
            "risk_day": pd.Timestamp(key[1]).date() if ok else None,
            "risk_reasons": why[key] if ok else None,
        }
        for alert_id, score, key, ok in zip(scored.index, scored["risk_score"], keys, has_score, strict=True)
    ]


async def save_scores(session: AsyncSession, rows: Sequence[dict[str, Any]]) -> None:
    """Overwrite each alert's current score (score_run_id says which run and model produced it)."""
    for i in range(0, len(rows), BATCH):
        await session.execute(update(Alert), list(rows[i : i + BATCH]))


async def finish_run(
    session: AsyncSession, run: ScoreRun, rows: Sequence[dict[str, Any]], inserted: int
) -> None:
    run.n_alerts_scored = sum(r["risk_score"] is not None for r in rows)
    run.n_alerts_unscored = len(rows) - run.n_alerts_scored
    run.n_model_alerts = inserted
    run.finished_at = datetime.now(UTC)
    await session.flush()
