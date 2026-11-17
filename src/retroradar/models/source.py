"""Marketplace sources and their collection runs (the data behind the Sources health page)."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from retroradar.models.base import Base, TimestampMixin
from retroradar.timeutil import utcnow


class SourceMode(enum.StrEnum):
    AUTO = "AUTO"  # collected by an adapter
    CAPTURE_ONLY = "CAPTURE_ONLY"  # automation not permitted/feasible; bookmarklet/URL import only
    PLANNED = "PLANNED"  # permitted, adapter not built yet


class SourceHealth(enum.StrEnum):
    UNKNOWN = "UNKNOWN"  # never run
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"  # partial failures in the last run
    BLOCKED = "BLOCKED"  # access refused (403/429/challenge) — never treated as listings removed
    SUSPENDED = "SUSPENDED"  # circuit breaker open until the next scheduled run
    DISABLED = "DISABLED"


class RunStatus(enum.StrEnum):
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


class Source(TimestampMixin, Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    country: Mapped[str] = mapped_column(String(2))
    region: Mapped[str] = mapped_column(String(2))  # "RO" or "EU"
    mode: Mapped[SourceMode] = mapped_column(Enum(SourceMode, native_enum=False, length=20))
    enabled: Mapped[bool] = mapped_column(default=True)
    health: Mapped[SourceHealth] = mapped_column(
        Enum(SourceHealth, native_enum=False, length=20), default=SourceHealth.UNKNOWN
    )
    # Why a source is capture-only or disabled, shown verbatim on the Sources page.
    status_note: Mapped[str | None] = mapped_column(Text)
    homepage: Mapped[str | None] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime)

    runs: Mapped[list[SourceRun]] = relationship(back_populates="source", order_by="SourceRun.id.desc()")


class SourceRun(Base):
    __tablename__ = "source_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus, native_enum=False, length=20), default=RunStatus.RUNNING)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    listings_seen: Mapped[int] = mapped_column(Integer, default=0)
    listings_new: Mapped[int] = mapped_column(Integer, default=0)
    listings_changed: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    trigger: Mapped[str] = mapped_column(String(20), default="manual")  # scheduled | manual | cli

    source: Mapped[Source] = relationship(back_populates="runs")

    @property
    def duration_seconds(self) -> float | None:
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()
