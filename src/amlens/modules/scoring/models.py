"""Postgres table for the scorer: one row per scoring run (audit: which model scored what, when).

The scores themselves live on the alerts (monitoring.models.Alert: risk_score, risk_day,
risk_reasons, score_run_id), because the analyst queue is one table ordered by risk.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from amlens.core.db import Base


class ScoreRun(Base):
    """One execution of scripts/score_alerts.py over a date range."""

    __tablename__ = "score_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    scorer_version: Mapped[str] = mapped_column(String(40))  # ScorerConfig.version, e.g. scorer-v1
    features_version: Mapped[str] = mapped_column(String(40))
    model_name: Mapped[str] = mapped_column(String(100))  # MLflow registry name
    model_version: Mapped[str] = mapped_column(String(20))  # MLflow registry version
    mlflow_run_id: Mapped[str] = mapped_column(String(64))  # the training run, with its params + metrics
    queue_config: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the full QueueConfig used
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # inclusive
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # exclusive
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    n_alerts_scored: Mapped[int | None] = mapped_column(Integer)
    n_alerts_unscored: Mapped[int | None] = mapped_column(Integer)  # account sent nothing in the window
    n_model_alerts: Mapped[int | None] = mapped_column(Integer)  # new M1 alerts (re-runs skip duplicates)
