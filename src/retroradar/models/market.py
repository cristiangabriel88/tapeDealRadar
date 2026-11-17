"""Working-unit prices found by searching a marketplace for a model (the Broken tab's comparables)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from retroradar.models.base import Base
from retroradar.timeutil import utcnow


class ModelPriceSearch(Base):
    """The last OLX search for one model. Only matching, non-broken results with a price are kept, and they are
    not stored as listings: they are asking prices for reference, not deals."""

    __tablename__ = "model_price_searches"

    model_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    query: Mapped[str] = mapped_column(String(120))
    searched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(10))  # OK | BLOCKED | FAILED
    error: Mapped[str | None] = mapped_column(String(300))
    comps: Mapped[list] = mapped_column(JSON, default=list)  # [{title, price, currency, url, posted_at}]
